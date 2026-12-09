import asyncio
import io
import logging
import os
import re
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from fastapi import HTTPException, Request
from fastapi.responses import Response
from PIL import Image, ImageOps, UnidentifiedImageError
from sqlalchemy import or_, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.workspace import in_workspace
from app.models.inventoryItem import InventoryItem
from app.models.photoUpload import PhotoUpload
from app.models.user import User
from app.services.photo_storage import delete_photo, read_photo, write_photo

LIMIT = 10 * 1024 * 1024
VERCEL_LIMIT = 4 * 1024 * 1024
PHOTO_SIZE = 1400
PHOTO_MAX_BYTES = 150_000
PHOTO_FILENAME = re.compile(r"[a-f0-9]{32}\.jpg")
MEDIA_PATH = "/api/v1/media/items/"
logger = logging.getLogger(__name__)


def normalize_photo(data: bytes) -> bytes:
    try:
        with Image.open(io.BytesIO(data)) as source:
            if source.format not in {"JPEG", "PNG", "WEBP"}:
                raise HTTPException(415, "Choose a JPEG, PNG or WebP photo")
            if source.width * source.height > 20_000_000:
                raise HTTPException(413, "Photo dimensions are too large")
            image = ImageOps.exif_transpose(source).convert("RGBA")
            image.thumbnail((PHOTO_SIZE, PHOTO_SIZE))
            while True:
                canvas = Image.new("RGB", (PHOTO_SIZE, PHOTO_SIZE), "white")
                offset = ((PHOTO_SIZE - image.width) // 2, (PHOTO_SIZE - image.height) // 2)
                canvas.paste(image, offset, image.getchannel("A"))
                for quality in (82, 72, 60, 45, 30):
                    output = io.BytesIO()
                    canvas.save(output, format="JPEG", quality=quality, optimize=True)
                    if output.tell() <= PHOTO_MAX_BYTES:
                        return output.getvalue()
                if image.size == (1, 1):
                    raise ValueError("Could not fit photo within the storage limit")
                # Keep the square dimensions even for unusually busy photos.
                image.thumbnail(
                    (max(1, image.width // 2), max(1, image.height // 2))
                )
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError) as error:
        raise HTTPException(422, "Invalid or unsupported photo") from error


async def receive_photo(request: Request) -> str:
    limit = VERCEL_LIMIT if os.environ.get("VERCEL") == "1" else LIMIT
    data = bytearray()
    async for chunk in request.stream():
        data.extend(chunk)
        if len(data) > limit:
            raise HTTPException(413, f"Photo must be smaller than {limit // (1024 * 1024)} MB")
    normalized = await asyncio.to_thread(normalize_photo, bytes(data))
    filename = uuid4().hex + ".jpg"
    await write_photo(filename, normalized)
    return filename


async def discard_photo(filename: str) -> None:
    # A cleanup outage must not hide a database error or turn a committed upload
    # into a failed request that the user will retry.
    try:
        await delete_photo(filename)
    except HTTPException:
        logger.warning("Could not clean up unattached item photo %s", filename)


async def photo_is_referenced(db: AsyncSession, filename: str) -> bool:
    item_reference = select(InventoryItem.id).where(
        InventoryItem.image_url.endswith("/" + filename)
    )
    staged_reference = select(PhotoUpload.token).where(
        PhotoUpload.filename == filename, PhotoUpload.inventory_item_id.is_(None)
    )
    # Files share one directory across workspaces, so check references globally.
    with in_workspace(None):
        reference = select(or_(item_reference.exists(), staged_reference.exists()))
        return bool(await db.scalar(reference))


async def discard_unreferenced_photo(db: AsyncSession, filename: str) -> None:
    try:
        referenced = await photo_is_referenced(db, filename)
    except SQLAlchemyError:
        logger.warning("Could not check references for item photo %s", filename, exc_info=True)
        return
    if not referenced:
        await discard_photo(filename)


async def stage_photo_service(request: Request, db: AsyncSession, user: User) -> dict[str, str]:
    # Lock expired rows so cleanup cannot race purchase attachment or another cleanup.
    expired = await db.scalars(
        select(PhotoUpload)
        .where(PhotoUpload.inventory_item_id.is_(None), PhotoUpload.expires_at < datetime.now(UTC))
        .limit(100)
        .with_for_update(skip_locked=True)
    )
    old_files = []
    for upload in expired:
        old_files.append(upload.filename)
        await db.delete(upload)
    filename = await receive_photo(request)
    token = uuid4().hex
    db.add(
        PhotoUpload(
            token=token,
            filename=filename,
            created_by=user.id,
            expires_at=datetime.now(UTC) + timedelta(hours=24),
        )
    )
    try:
        await db.commit()
    except Exception:
        await db.rollback()
        await discard_photo(filename)
        raise
    for old in old_files:
        await discard_unreferenced_photo(db, old)
    return {"token": token, "image_url": f"{MEDIA_PATH}{filename}"}


async def lock_item_for_photo(db: AsyncSession, item_id: int) -> InventoryItem:
    item = await db.scalar(
        select(InventoryItem).where(InventoryItem.id == item_id).with_for_update(of=InventoryItem)
    )
    if item is None:
        raise HTTPException(404, "Item not found")
    return item


async def commit_item_photo(
    db: AsyncSession,
    request: Request,
    item: InventoryItem,
    image_url: str | None,
    uploaded_filename: str | None = None,
) -> InventoryItem:
    previous_url = item.image_url
    item.image_url = image_url
    try:
        await db.commit()
    except Exception:
        await db.rollback()
        if uploaded_filename is not None:
            await discard_photo(uploaded_filename)
        raise

    if previous_url and previous_url != image_url:
        filename = previous_url.rsplit("/", 1)[-1]
        if PHOTO_FILENAME.fullmatch(filename):
            local_url = request.url_for("read_item_photo", filename=filename)
            if previous_url in {
                f"{MEDIA_PATH}{filename}",
                str(local_url.replace(scheme="http")),
                str(local_url.replace(scheme="https")),
            }:
                await discard_unreferenced_photo(db, filename)
    return item


async def update_item_image_service(
    item_id: int, image_url: str | None, request: Request, db: AsyncSession
) -> InventoryItem:
    item = await lock_item_for_photo(db, item_id)
    return await commit_item_photo(db, request, item, image_url)


async def upload_photo_service(item_id: int, request: Request, db: AsyncSession) -> InventoryItem:
    item = await lock_item_for_photo(db, item_id)
    filename = await receive_photo(request)
    image_url = str(request.url_for("read_item_photo", filename=filename))
    return await commit_item_photo(db, request, item, image_url, uploaded_filename=filename)


async def read_item_photo_service(filename: str, user: User, db: AsyncSession) -> Response:
    if not PHOTO_FILENAME.fullmatch(filename):
        raise HTTPException(404, "Photo not found")
    owned = await db.scalar(
        select(InventoryItem.id).where(InventoryItem.image_url.endswith("/" + filename)).limit(1)
    )
    staged = await db.scalar(
        select(PhotoUpload.token)
        .where(
            PhotoUpload.filename == filename,
            PhotoUpload.created_by == user.id,
            PhotoUpload.inventory_item_id.is_(None),
            PhotoUpload.expires_at > datetime.now(UTC),
        )
        .limit(1)
    )
    if owned is None and staged is None:
        raise HTTPException(404, "Photo not found")
    return Response(
        await read_photo(filename),
        media_type="image/jpeg",
        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
    )
