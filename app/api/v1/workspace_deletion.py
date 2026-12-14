"""Delete business records across Factory and Showroom with administrator confirmation."""

import asyncio
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import BaseModel, Field, SecretStr, StringConstraints
from redis.exceptions import RedisError
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.core.authorization import AdminUser
from app.core.config import settings
from app.core.database import get_db
from app.core.redis import redis
from app.core.security import verify_password
from app.core.workspace import workspace_mode
from app.models import InventoryItem, PhotoUpload, User, WorkspaceDeletion
from app.services.item_photos_service import MEDIA_PATH, PHOTO_FILENAME, photo_is_referenced
from app.services.photo_storage import delete_photo
from app.services.workspace_deletion import business_table_names


class DeletionRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def handle(request: Request):
            try:
                return await handler(request)
            except RequestValidationError as error:
                # Missing fields and malformed JSON can echo the entire password-bearing body.
                errors = [
                    {key: item[key] for key in ("loc", "msg", "type")} for item in error.errors()
                ]
                raise HTTPException(422, detail=errors) from None

        return handle


router = APIRouter(
    prefix="/administration/workspace-data",
    tags=["Administration"],
    route_class=DeletionRoute,
)
Database = Annotated[AsyncSession, Depends(get_db)]
CLEANUP_BATCH_SIZE = 10


class DeleteRequest(BaseModel):
    request_id: UUID
    confirmation: Literal["DELETE WORKSPACE DATA"]
    backup_reference: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=256)
    ]
    password: SecretStr = Field(repr=False)


class DeletionResult(BaseModel):
    id: UUID
    deleted_at: datetime
    photos_pending: int


class DeletionStatus(BaseModel):
    enabled: bool
    deletion: DeletionResult | None = None


def require_deletion_admin(user: AdminUser) -> User:
    if workspace_mode() != "both" or not settings.enable_workspace_deletion:
        raise HTTPException(403, "Workspace deletion is disabled")
    return user


DeletionAdmin = Annotated[User, Depends(require_deletion_admin)]


def deletion_result(deletion: WorkspaceDeletion) -> DeletionResult:
    return DeletionResult(
        id=deletion.id,
        deleted_at=deletion.deleted_at,
        photos_pending=len(deletion.pending_photos),
    )


@router.get("", response_model=DeletionStatus)
async def deletion_status(user: AdminUser, db: Database) -> DeletionStatus:
    if workspace_mode() != "both" or not settings.enable_workspace_deletion:
        return DeletionStatus(enabled=False)
    deletion = await db.scalar(
        select(WorkspaceDeletion)
        .order_by(
            (func.jsonb_array_length(WorkspaceDeletion.pending_photos) > 0).desc(),
            WorkspaceDeletion.deleted_at.desc(),
        )
        .limit(1)
    )
    return DeletionStatus(enabled=True, deletion=deletion_result(deletion) if deletion else None)


async def confirm_admin_password(password: SecretStr, user: AdminUser) -> None:
    value = password.get_secret_value()
    if not 1 <= len(value) <= 1024:
        raise HTTPException(400, "Enter your current password")
    key = f"workspace-deletion:password-attempts:{user.id}"
    try:
        async with redis.pipeline() as pipeline:
            pipeline.incr(key)
            pipeline.expire(key, 300, nx=True)
            attempts, _ = await pipeline.execute()
        if attempts > 5:
            raise HTTPException(429, "Too many password attempts. Try again in five minutes.")
        valid = await run_in_threadpool(verify_password, value, user.password_hash)
        if not valid:
            raise HTTPException(400, "Current password is incorrect")
        await redis.delete(key)
    except RedisError as error:
        raise HTTPException(503, "Password verification is temporarily unavailable") from error


async def managed_photo_names(request: Request, db: AsyncSession) -> list[str]:
    # Core selects ignore the active Factory/Showroom filter.
    photos = set(await db.scalars(select(PhotoUpload.__table__.c.filename)))
    image_url = InventoryItem.__table__.c.image_url
    urls = await db.scalars(select(image_url).where(image_url.is_not(None)).distinct())
    for url in urls:
        filename = url.rsplit("/", 1)[-1]
        if PHOTO_FILENAME.fullmatch(filename):
            local_url = request.url_for("read_item_photo", filename=filename)
            if url in {
                f"{MEDIA_PATH}{filename}",
                str(local_url.replace(scheme="http")),
                str(local_url.replace(scheme="https")),
            }:
                photos.add(filename)
    return sorted(name for name in photos if PHOTO_FILENAME.fullmatch(name))


@router.post("/delete", response_model=DeletionResult)
async def delete_workspace_data(
    data: DeleteRequest, request: Request, db: Database, user: DeletionAdmin
) -> DeletionResult:
    previous = await db.get(WorkspaceDeletion, data.request_id)
    if previous is not None:
        return deletion_result(previous)

    await confirm_admin_password(data.password, user)
    names = business_table_names(db)
    try:
        await db.execute(text("SET LOCAL lock_timeout = '5s'"))
        await db.execute(text(f"LOCK TABLE {names} IN ACCESS EXCLUSIVE MODE"))
        previous = await db.get(WorkspaceDeletion, data.request_id)
        if previous is not None:
            return deletion_result(previous)
        deletion = WorkspaceDeletion(
            id=data.request_id,
            owner_id=user.id,
            backup_reference=data.backup_reference,
            pending_photos=await managed_photo_names(request, db),
        )
        # Printed barcodes must not resolve to unrelated pieces after a reset.
        await db.execute(text(f"TRUNCATE TABLE {names} CONTINUE IDENTITY"))
        db.add(deletion)
        await db.flush()
        result = deletion_result(deletion)
        await db.commit()
    except DBAPIError as error:
        await db.rollback()
        raise HTTPException(
            409, "Deletion could not finish. Stop other activity and retry."
        ) from error
    return result


@router.post("/{deletion_id}/photos", response_model=DeletionResult)
async def clean_up_photos(deletion_id: UUID, db: Database, user: DeletionAdmin) -> DeletionResult:
    deletion = await db.get(WorkspaceDeletion, deletion_id, with_for_update=True)
    if deletion is None:
        raise HTTPException(404, "Workspace deletion record not found")

    batch = deletion.pending_photos[:CLEANUP_BATCH_SIZE]
    pending = deletion.pending_photos[CLEANUP_BATCH_SIZE:]
    for filename in batch:
        if await photo_is_referenced(db, filename):
            continue
        try:
            async with asyncio.timeout(2):
                await delete_photo(filename)
        except (HTTPException, TimeoutError):
            pending.append(filename)

    deletion.pending_photos = pending
    result = deletion_result(deletion)
    await db.commit()
    return result
