from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import and_, func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.workspace import active_unit
from app.models.factory import FactoryWeightLine
from app.models.goldPurities import GoldPurity
from app.models.inventoryItem import InventoryItem
from app.models.inventoryMovement import InventoryMovement
from app.models.inventoryStock import InventoryStock
from app.models.operations import InternalInvoiceLine, ProductionPiece
from app.models.product import Product
from app.models.purchaseItem import PurchaseItem
from app.schemas.inventory import (
    InventoryItemCreate,
    InventoryItemUpdate,
    InventoryLabelDetails,
    InventoryMovementCreate,
    InventoryMovementUpdate,
    InventoryStockCreate,
    InventoryStockUpdate,
    StockCheckItem,
    StockCheckSnapshot,
)
from app.services.barcodes import BARCODE_ATTEMPTS, generate_barcode


async def create_item(
    db: AsyncSession,
    item_data: InventoryItemCreate,
) -> InventoryItem:

    # PostgreSQL arbitrates uniqueness so concurrent requests cannot share a code.
    # A barcode collision retries only this insert, preserving the purchase transaction.
    for _ in range(BARCODE_ATTEMPTS):
        statement = (
            insert(InventoryItem)
            .values(
                unit=active_unit(),
                purchase_item_id=item_data.purchase_item_id,
                production_piece_id=item_data.production_piece_id,
                location_id=item_data.location_id,
                barcode=generate_barcode("GI"),
                image_url=str(item_data.image_url) if item_data.image_url is not None else None,
                status=item_data.status,
            )
            .on_conflict_do_nothing(index_elements=[InventoryItem.barcode])
            .returning(InventoryItem)
        )
        item = await db.scalar(statement)
        if item is not None:
            return item
    raise ValueError("Could not generate a unique item barcode; retry the purchase")


async def get_item(
    db: AsyncSession,
    item_id: int,
) -> InventoryItem | None:
    return await db.scalar(select(InventoryItem).where(InventoryItem.id == item_id))


async def stock_check_snapshot(db: AsyncSession, location_id: int | None) -> StockCheckSnapshot:
    expected = InventoryItem.status == "in_stock"
    if location_id is not None:
        expected = and_(expected, InventoryItem.location_id == location_id)
    rows = (
        await db.execute(
            select(
                InventoryItem.id,
                InventoryItem.barcode,
                InventoryItem.location_id,
                Product.name.label("product_name"),
                func.coalesce(PurchaseItem.weight, ProductionPiece.weight).label("weight"),
                expected.label("expected"),
            )
            .select_from(InventoryItem)
            .outerjoin(PurchaseItem, InventoryItem.purchase_item_id == PurchaseItem.id)
            .outerjoin(ProductionPiece, InventoryItem.production_piece_id == ProductionPiece.id)
            .join(
                Product,
                Product.id == func.coalesce(PurchaseItem.product_id, ProductionPiece.product_id),
            )
            # A legacy numeric barcode may collide with a printed six-digit label.
            .where(or_(expected, InventoryItem.barcode.regexp_match(r"^[0-9]{6}$")))
            .order_by(InventoryItem.id)
        )
    ).mappings()
    items = []
    other_numeric_barcodes = []
    for row in rows:
        if row["expected"]:
            items.append(StockCheckItem.model_validate(row))
        else:
            other_numeric_barcodes.append(row["barcode"])
    return StockCheckSnapshot(items=items, other_numeric_barcodes=other_numeric_barcodes)


async def get_item_cost_components(
    db: AsyncSession, item: InventoryItem
) -> tuple[Decimal | None, Decimal]:
    """Return the piece's gold and making inputs for current quote valuation."""
    if item.acquisition_internal_id is not None:
        acquisition = await db.scalar(
            select(InternalInvoiceLine).where(
                InternalInvoiceLine.invoice_id == item.acquisition_internal_id,
                InternalInvoiceLine.inventory_item_id == item.id,
            )
        )
        if acquisition is not None:
            return acquisition.gold_24k, acquisition.making_usd
    if item.purchase_item is not None:
        return None, item.purchase_item.weight * item.purchase_item.making_charge
    piece = item.production_piece
    return piece.gold_charge_24k, piece.making_charge


async def get_inventory_label_details(
    db: AsyncSession, item_ids: list[int]
) -> list[InventoryLabelDetails]:
    rows = await db.execute(
        select(
            InventoryItem.id,
            func.coalesce(PurchaseItem.weight, ProductionPiece.weight),
            GoldPurity.karat,
            FactoryWeightLine.making_per_gram,
            InternalInvoiceLine.making_usd,
            PurchaseItem.making_charge,
            ProductionPiece.making_charge,
        )
        .outerjoin(PurchaseItem, PurchaseItem.id == InventoryItem.purchase_item_id)
        .outerjoin(ProductionPiece, ProductionPiece.id == InventoryItem.production_piece_id)
        .join(
            Product,
            Product.id == func.coalesce(PurchaseItem.product_id, ProductionPiece.product_id),
        )
        .join(GoldPurity, GoldPurity.id == Product.purity_id)
        .outerjoin(
            FactoryWeightLine,
            and_(
                FactoryWeightLine.invoice_id == InventoryItem.acquisition_internal_id,
                FactoryWeightLine.purity_id == Product.purity_id,
            ),
        )
        .outerjoin(
            InternalInvoiceLine,
            and_(
                InternalInvoiceLine.invoice_id == InventoryItem.acquisition_internal_id,
                InternalInvoiceLine.inventory_item_id == InventoryItem.id,
            ),
        )
        .where(InventoryItem.id.in_(item_ids))
    )
    labels = []
    for (
        item_id,
        weight,
        karat,
        factory_rate,
        receipt_total,
        purchase_rate,
        production_total,
    ) in rows:
        rate = factory_rate
        if rate is None:
            if receipt_total is None and purchase_rate is not None:
                rate = purchase_rate
            elif weight > 0:
                # Legacy piece-level invoices and production store a total in USD.
                total = receipt_total if receipt_total is not None else production_total
                if total is not None:
                    rate = (total / weight).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
        labels.append(
            InventoryLabelDetails(id=item_id, weight=weight, karat=karat, making_per_gram=rate)
        )
    return labels


async def update_item(
    db: AsyncSession,
    item: InventoryItem,
    item_data: InventoryItemUpdate,
) -> InventoryItem:
    update_data = item_data.model_dump(
        exclude_unset=True,
    )
    for field, value in update_data.items():
        if field == "image_url" and value is not None:
            value = str(value)
        setattr(item, field, value)

    await db.flush()

    return item


async def create_stock(
    db: AsyncSession,
    stock_data: InventoryStockCreate,
) -> InventoryStock:

    stock = InventoryStock(
        purchase_stock_id=stock_data.purchase_stock_id,
    )
    db.add(stock)
    await db.flush()
    return stock


async def get_stock(
    db: AsyncSession,
    stock_id: int,
) -> InventoryStock | None:
    return await db.scalar(select(InventoryStock).where(InventoryStock.id == stock_id))


async def update_stock(
    db: AsyncSession,
    stock: InventoryStock,
    stock_data: InventoryStockUpdate,
) -> InventoryStock:
    update_data = stock_data.model_dump(
        exclude_unset=True,
    )

    for field, value in update_data.items():
        setattr(stock, field, value)

    await db.flush()

    return stock


async def create_movement(
    db: AsyncSession,
    movement_data: InventoryMovementCreate,
) -> InventoryMovement:

    movement = InventoryMovement(
        inventory_item_id=movement_data.inventory_item_id,
        movement_type=movement_data.movement_type,
        from_location_id=movement_data.from_location_id,
        to_location_id=movement_data.to_location_id,
        created_by=movement_data.created_by,
        sale_id=movement_data.sale_id,
    )
    db.add(movement)
    await db.flush()
    return movement


async def get_movement(
    db: AsyncSession,
    movement_id: int,
) -> InventoryMovement | None:
    return await db.scalar(select(InventoryMovement).where(InventoryMovement.id == movement_id))


async def update_movement(
    db: AsyncSession,
    movement: InventoryMovement,
    movement_data: InventoryMovementUpdate,
) -> InventoryMovement:
    update_data = movement_data.model_dump(
        exclude_unset=True,
    )

    for field, value in update_data.items():
        setattr(movement, field, value)

    await db.flush()

    return movement
