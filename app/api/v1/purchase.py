from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.authorization import AdminUser, CashierUser
from app.core.database import get_db
from app.core.pagination import paginate
from app.core.workspace import require_showroom_enabled
from app.models.purchase import Purchase
from app.schemas.purchases import (
    CustomerBulkPurchaseCreate,
    PurchaseCreate,
    PurchaseItemResponse,
    PurchaseResponse,
    PurchaseStockResponse,
    PurchaseUpdate,
    PurchaseVoid,
)
from app.services.idempotency import IdempotencyKey, claim_operation, complete_operation
from app.services.purchase_corrections import update_purchase, void_purchase
from app.services.purchase_service import (
    create_customer_bulk_purchase,
    create_item_purchase,
    get_purchase,
    get_purchase_items,
    get_purchase_stock,
    purchase_contains_item,
)

router = APIRouter(
    prefix="/purchases",
    tags=["Purchases"],
)


@router.post(
    "/item",
    dependencies=[Depends(require_showroom_enabled)],
    response_model=PurchaseResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_items_purchase_endpoint(
    purchase_data: PurchaseCreate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: AdminUser,
    idempotency_key: IdempotencyKey,
) -> PurchaseResponse:

    receipt, replayed = await claim_operation(
        db, current_user.id, "purchase:item", idempotency_key, purchase_data
    )
    if replayed:
        return PurchaseResponse.model_validate(receipt.response_data)
    purchase_data = purchase_data.model_copy(
        update={"created_by": current_user.id, "created_at": datetime.now(UTC)}
    )
    try:
        purchase = await create_item_purchase(
            db,
            purchase_data,
            commit=False,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    result = PurchaseResponse.model_validate(purchase)
    await complete_operation(db, receipt, result)
    return result


@router.post("/stock", include_in_schema=False)
async def retired_supplier_bulk_purchase(user: AdminUser):
    raise HTTPException(
        410,
        "Supplier bulk purchases are retired. "
        "Record an item purchase and use supplier settlements for payments.",
    )


@router.post("/customer-stock", response_model=PurchaseResponse, status_code=201)
async def customer_stock_purchase(
    data: CustomerBulkPurchaseCreate,
    db: Annotated[AsyncSession, Depends(get_db)],
    user: CashierUser,
    idempotency_key: IdempotencyKey,
):
    receipt, replayed = await claim_operation(
        db, user.id, "purchase:customer-stock", idempotency_key, data
    )
    if replayed:
        return PurchaseResponse.model_validate(receipt.response_data)
    try:
        purchase = await create_customer_bulk_purchase(db, data, user.id)
        result = PurchaseResponse.model_validate(purchase)
        await complete_operation(db, receipt, result)
        return result
    except ValueError as error:
        await db.rollback()
        raise HTTPException(409, str(error)) from error


@router.get(
    "/{purchase_id}",
    response_model=PurchaseResponse,
)
async def get_purchase_endpoint(
    purchase_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> PurchaseResponse:
    purchase = await get_purchase(
        db,
        purchase_id,
    )
    if purchase is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="purchase not found",
        )
    return purchase


@router.patch("/{purchase_id}", response_model=PurchaseResponse)
async def correct_purchase(
    purchase_id: int,
    data: PurchaseUpdate,
    db: Annotated[AsyncSession, Depends(get_db)],
    user: AdminUser,
):
    return await update_purchase(db, purchase_id, data)


@router.post("/{purchase_id}/void", response_model=PurchaseResponse)
async def void_purchase_endpoint(
    purchase_id: int,
    data: PurchaseVoid,
    db: Annotated[AsyncSession, Depends(get_db)],
    user: AdminUser,
):
    return await void_purchase(db, purchase_id, data.reason, user.id)


@router.get(
    "",
    response_model=list[PurchaseResponse],
)
async def list_records(
    db: Annotated[AsyncSession, Depends(get_db)],
    response: Response,
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    location_id: int | None = Query(None, gt=0),
    q: str | None = Query(None, min_length=1, max_length=50),
) -> list[PurchaseResponse]:
    statement = select(Purchase)
    if location_id is not None:
        statement = statement.where(Purchase.location_id == location_id)
    if q and (query := q.strip()):
        statement = statement.where(
            or_(
                Purchase.invoice_number.icontains(query, autoescape=True),
                purchase_contains_item(query),
            )
        )
    return await paginate(db, statement.order_by(Purchase.id), response, limit, offset)


@router.get(
    "/items/{purchase_id}",
    dependencies=[Depends(require_showroom_enabled)],
    response_model=list[PurchaseItemResponse],
)
async def get_purchase_items_endpoint(
    purchase_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> list[PurchaseItemResponse]:

    return await get_purchase_items(db, purchase_id)


@router.get(
    "/stock/{purchase_id}",
    response_model=PurchaseStockResponse,
)
async def get_purchase_stock_endpoint(
    purchase_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> PurchaseStockResponse:
    purchase = await get_purchase_stock(
        db,
        purchase_id,
    )
    if purchase is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="purchase not found",
        )
    return purchase
