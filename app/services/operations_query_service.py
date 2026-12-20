"""Workspace queries, history and report serialization."""

from datetime import date
from decimal import Decimal

from fastapi import HTTPException, Response
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.pagination import paginate
from app.core.workspace import active_unit, in_workspace, require_both, workspace_mode
from app.models import (
    CashEntry,
    CashReconciliation,
    InventoryBalance,
    InventoryItem,
    InventoryMovement,
    InventoryService,
    ItemReturn,
    PhotoUpload,
    Purchase,
    Sale,
    StockTransferRecord,
    SupplierLedgerEntry,
    User,
    UserRole,
)
from app.models.operations import (
    InternalInvoice,
    InternalPayment,
    OperationDocument,
    ProductionBatch,
    ProductionPiece,
)
from app.models.user import enabled_roles, workspace_for_role
from app.schemas.operations import StaffWorkspaceUpdate
from app.schemas.user import UserResponse
from app.services.gold_replacement import gold_replacement

LEGACY_MODELS = {
    "purchase": Purchase,
    "sale": Sale,
    "cash": CashEntry,
    "stock": InventoryBalance,
    "item": InventoryItem,
    "supplier_entry": SupplierLedgerEntry,
    "reconciliation": CashReconciliation,
    "return": ItemReturn,
    "movement": InventoryMovement,
    "service": InventoryService,
    "transfer": StockTransferRecord,
    "photo": PhotoUpload,
}


def record(row):
    return {
        column.name: str(value)
        if isinstance(value := getattr(row, column.name), Decimal)
        else value
        for column in row.__table__.columns
    }


async def workspaces(user: User):
    access = workspace_mode() if user.role == UserRole.ADMIN else workspace_for_role(user.role)
    allowed = ["showroom", "factory"] if access == "both" else [access]
    return {
        "units": allowed,
        "can_review_legacy": access == "both",
        "active_unit": active_unit(),
    }


async def overview(db: AsyncSession, user: User, location_id: int | None = None):
    unit = active_unit()
    cash = select(func.coalesce(func.sum(CashEntry.amount_usd), 0))
    gold = select(InventoryBalance).order_by(
        InventoryBalance.location_id, InventoryBalance.purity_id, InventoryBalance.placement
    )
    pieces = (
        select(func.count()).select_from(InventoryItem).where(InventoryItem.status == "in_stock")
    )
    if location_id:
        cash = cash.where(CashEntry.location_id == location_id)
        gold = gold.where(InventoryBalance.location_id == location_id)
        pieces = pieces.where(InventoryItem.location_id == location_id)
    from app.services.factory_service import stock

    return {
        "finished": [] if workspace_mode() == "showroom" else await stock(db, location_id),
        "unit": unit,
        "cash_usd": str(await db.scalar(cash)) if user.role != "employee" else None,
        "available_pieces": 0 if workspace_mode() == "factory" else await db.scalar(pieces),
        "bulk": [record(row) for row in await db.scalars(gold)],
        "gold_replacement": await gold_replacement(db, location_id) if unit == "showroom" else None,
    }


async def history(db: AsyncSession, response: Response, limit: int = 50, offset: int = 0):
    unit = active_unit()
    statement = select(OperationDocument).where(
        or_(OperationDocument.unit == unit, OperationDocument.other_unit == unit)
    )
    if workspace_mode() != "both":
        statement = statement.where(OperationDocument.other_unit.is_(None))
    rows = await paginate(
        db,
        statement.order_by(OperationDocument.id.desc()),
        response,
        limit,
        offset,
    )
    return [record(row) for row in rows]


async def production_history(
    db: AsyncSession, response: Response, limit: int = 50, offset: int = 0
):
    rows = await paginate(
        db, select(ProductionBatch).order_by(ProductionBatch.id.desc()), response, limit, offset
    )
    return [record(row) for row in rows]


async def production_detail(batch_id: int, db: AsyncSession):
    batch = await db.get(ProductionBatch, batch_id)
    if batch is None:
        raise HTTPException(404, "Production batch not found")
    pieces = list(
        await db.scalars(
            select(ProductionPiece)
            .where(ProductionPiece.batch_id == batch.id)
            .order_by(ProductionPiece.id)
        )
    )
    with in_workspace(None if workspace_mode() == "both" else active_unit()):
        inventory = list(
            await db.scalars(
                select(InventoryItem).where(
                    InventoryItem.production_piece_id.in_([piece.id for piece in pieces])
                )
            )
        )
    by_piece = {item.production_piece_id: item for item in inventory}
    return {
        **record(batch),
        "pieces": [
            {**record(row), "barcode": by_piece[row.id].barcode if row.id in by_piece else None}
            for row in pieces
        ],
    }


async def internal_invoices(db: AsyncSession, response: Response, limit: int = 50, offset: int = 0):
    rows = await paginate(
        db, select(InternalInvoice).order_by(InternalInvoice.id.desc()), response, limit, offset
    )
    reversed_ids = await reverse_references(db, InternalInvoice, rows)
    return [{**record(row), "is_reversed": row.id in reversed_ids} for row in rows]


async def reverse_references(db, model, rows):
    return set(
        await db.scalars(
            select(model.reversal_of_id).where(model.reversal_of_id.in_([row.id for row in rows]))
        )
    )


async def internal_payments(db: AsyncSession, response: Response, limit: int = 50, offset: int = 0):
    rows = await paginate(
        db, select(InternalPayment).order_by(InternalPayment.id.desc()), response, limit, offset
    )
    documents = await db.execute(
        select(OperationDocument.id, OperationDocument.note).where(
            OperationDocument.id.in_([row.operation_id for row in rows])
        )
    )
    notes = dict(documents.tuples().all())
    reversed_ids = await reverse_references(db, InternalPayment, rows)
    return [
        {**record(row), "note": notes[row.operation_id], "is_reversed": row.id in reversed_ids}
        for row in rows
    ]


async def legacy(
    db: AsyncSession, response: Response, kind: str = "purchase", limit: int = 50, offset: int = 0
):
    model = LEGACY_MODELS.get(kind)
    if model is None:
        raise HTTPException(422, "Unknown historical record type")
    with in_workspace(None):
        rows = await paginate(
            db,
            select(model).where(model.unit.is_(None)).order_by(model.id),
            response,
            limit,
            offset,
        )
    return [record(row) for row in rows]


async def profit(
    db: AsyncSession, period: str | date, company: bool = False, location_id: int | None = None
):
    from app.services.workspace_reports import profit_report

    if company:
        require_both()
    unit = "company" if company else active_unit()
    if unit == "legacy":
        raise HTTPException(
            409, "Classify historical ownership before using workspace profit reports"
        )
    try:
        result = await profit_report(db, period, unit, location_id)
    except (ValueError, OverflowError) as error:
        label = "day" if isinstance(period, date) else "month"
        raise HTTPException(422, f"Invalid reporting {label}") from error
    return {
        key: str(value) if isinstance(value, Decimal) else value for key, value in result.items()
    }


async def internal_resources(db: AsyncSession, user: User, unit: str, location_id: int):
    if unit not in {"factory", "showroom"}:
        raise HTTPException(422, "Choose Factory or Showroom")
    with in_workspace(unit):
        return await overview(db, user, location_id)


async def lock_staff(db: AsyncSession, user_id: int, admin_id: int) -> User:
    accounts = {
        row.id: row
        for row in await db.scalars(
            select(User)
            .where(User.id.in_({user_id, admin_id}))
            .order_by(User.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    }
    admin = accounts.get(admin_id)
    if admin is None or not admin.is_active or admin.role != UserRole.ADMIN:
        raise HTTPException(403, "An active admin account is required")
    staff = accounts.get(user_id)
    if staff is None or staff.role not in enabled_roles():
        raise HTTPException(404, "Staff account not found")
    return staff


async def staff_workspace(
    user_id: int, data: StaffWorkspaceUpdate, db: AsyncSession, admin_id: int
):
    staff = await lock_staff(db, user_id, admin_id)
    changes = data.model_dump(exclude_unset=True)
    role = changes.get("role", staff.role)
    if role not in enabled_roles():
        raise HTTPException(403, "This staff role is disabled")
    if user_id == admin_id and (role != UserRole.ADMIN or changes.get("is_active") is False):
        raise HTTPException(409, "You cannot deactivate or demote your own admin account")
    if staff.role != UserRole.ADMIN and role == UserRole.ADMIN:
        raise HTTPException(
            409, "Use the administrator provisioning workflow to grant admin access"
        )
    changes["workspace_access"] = workspace_for_role(role)
    for field, value in changes.items():
        setattr(staff, field, value)
    await db.commit()
    return UserResponse.model_validate(staff)


async def delete_staff(user_id: int, db: AsyncSession, admin_id: int) -> None:
    if user_id == admin_id:
        raise HTTPException(409, "You cannot delete your own admin account")
    staff = await lock_staff(db, user_id, admin_id)
    await db.delete(staff)
    await db.commit()


async def staff_list(db: AsyncSession, response: Response, limit: int = 50, offset: int = 0):
    statement = select(User).where(User.role.in_(enabled_roles())).order_by(User.id)
    rows = await paginate(db, statement, response, limit, offset)
    return [UserResponse.model_validate(row).model_dump(mode="json") for row in rows]
