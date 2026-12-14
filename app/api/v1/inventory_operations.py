from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.authorization import AdminUser, CashierUser
from app.core.database import get_db
from app.core.workspace import require_showroom_enabled
from app.schemas.inventory_operations import (
    ItemReturnCreate,
    ItemTransfer,
    StockTransfer,
    StockTransferResponse,
)
from app.services.idempotency import IdempotencyKey
from app.services.inventory_operations_service import (
    return_item_service,
    transfer_item_service,
    transfer_stock_service,
)
from app.services.transaction_validation import require_active_location

router = APIRouter(prefix="/inventory", tags=["Inventory operations"])
pieces = APIRouter(dependencies=[Depends(require_showroom_enabled)])
Database = Annotated[AsyncSession, Depends(get_db)]


async def active_location(db, location_id):
    try:
        await require_active_location(db, location_id)
    except ValueError as error:
        raise HTTPException(409, str(error)) from error


@pieces.post("/items/{item_id}/transfer")
async def transfer_item(
    item_id: int, data: ItemTransfer, db: Database, user: AdminUser
) -> dict[str, int | str]:
    return await transfer_item_service(item_id, data, db, user)


@pieces.post("/returns", status_code=201)
async def return_item(
    data: ItemReturnCreate, db: Database, user: CashierUser
) -> dict[str, int | str | Decimal]:
    return await return_item_service(data, db, user)


@router.post("/stocks/transfer", response_model=StockTransferResponse)
async def transfer_stock(
    data: StockTransfer, db: Database, user: AdminUser, idempotency_key: IdempotencyKey
) -> StockTransferResponse:
    return await transfer_stock_service(data, db, user, idempotency_key)


router.include_router(pieces)
