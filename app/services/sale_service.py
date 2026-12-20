from datetime import datetime
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.cashLedger import CashEntry
from app.models.goldPurities import GoldPurity
from app.models.inventoryBalance import InventoryBalance
from app.models.inventoryItem import InventoryItem
from app.models.operations import ProductionPiece
from app.models.product import Product
from app.models.purchaseItem import PurchaseItem
from app.models.saleItem import SaleItem
from app.models.sales import Sale
from app.models.saleStock import SaleStock
from app.schemas.inventory import (
    InventoryMovementCreate,
)
from app.schemas.inventoryBalance import (
    InventoryBalanceUpdate,
)
from app.schemas.sales import (
    SaleCreate,
    SaleItemResponse,
    SaleStockCreate,
)
from app.services.customer_pricing import snapshot, trade_quote
from app.services.gold_price import effective_quote, get_quote, price_per_gram, require_fresh_quote
from app.services.inventory_service import (
    create_movement,
)
from app.services.inventoryBalance_service import (
    inventory_balance_update,
)
from app.services.supplier_ledger_service import post_entry
from app.services.trade_item_search import item_matches
from app.services.transaction_validation import require_active_location, require_active_supplier


async def create_item_sale(
    db: AsyncSession,
    sale_data: SaleCreate,
    *,
    commit: bool = True,
) -> Sale:
    try:
        await require_active_location(db, sale_data.location_id)
        quote = await effective_quote(db, get_quote)
        require_fresh_quote(quote)
        quote = await trade_quote(db, quote, "sell")
        sale = Sale(
            **snapshot(quote),
            **sale_data.model_dump(exclude={"items"}, exclude_none=True),
            gold_quote_at=datetime.fromisoformat(quote["fetched_at"]),
        )
        db.add(sale)

        await db.flush()

        # Lock in a consistent order so overlapping multi-item sales cannot deadlock.
        ids = [line.inventory_item_id for line in sale_data.items]
        if len(ids) != len(set(ids)):
            raise ValueError("An item may appear only once in a sale")
        locked = await db.scalars(
            select(InventoryItem)
            .where(InventoryItem.id.in_(ids))
            .order_by(InventoryItem.id)
            .with_for_update(of=InventoryItem)
        )
        items = {item.id: item for item in locked}
        purity_ids = {item.origin_line.product.purity_id for item in items.values()}
        purities = {id: await db.get(GoldPurity, id) for id in sorted(purity_ids)}
        for line in sale_data.items:
            item = items.get(line.inventory_item_id)
            if item is None:
                raise ValueError(f"Inventory item {line.inventory_item_id} does not exist")
            if item.location_id != sale.location_id:
                raise ValueError("Item is not at the sale location")
            if item.status != "in_stock":
                raise ValueError(f"Inventory item {item.id} is not available for sale")
            db.add(
                SaleItem(
                    sale_id=sale.id,
                    inventory_item_id=item.id,
                    gold_price_per_gram=price_per_gram(
                        quote, purities[item.origin_line.product.purity_id]
                    ),
                    discount=line.discount,
                    cost_usd=item.cost_basis_usd,
                    company_cost_usd=item.company_cost_usd
                    if item.company_cost_usd is not None
                    else item.cost_basis_usd,
                    sell_price=line.sell_price,
                )
            )
            item.status = "sold"
            await create_movement(
                db,
                InventoryMovementCreate(
                    inventory_item_id=item.id,
                    movement_type="sale",
                    from_location_id=item.location_id,
                    created_by=sale.created_by,
                    sale_id=sale.id,
                ),
            )
        db.add(
            CashEntry(
                sale_id=sale.id,
                location_id=sale.location_id,
                kind="sale",
                amount_usd=sum((line.sell_price for line in sale_data.items), Decimal("0")),
                created_by=sale.created_by,
            )
        )
        await db.flush()
        if commit:
            await db.commit()
        await db.refresh(sale)
    except Exception:
        await db.rollback()
        raise
    return sale


async def create_stock_sale(
    db: AsyncSession,
    sale_data: SaleStockCreate,
) -> Sale:
    try:
        await require_active_location(db, sale_data.location_id)
        await require_active_supplier(db, sale_data.item.supplier_id)
    except Exception:
        await db.rollback()
        raise
    purity = await db.get(GoldPurity, sale_data.item.gold_purity_id)
    if purity is None:
        raise ValueError("Purity not found")
    quote = await effective_quote(db, get_quote)
    require_fresh_quote(quote)
    sale = Sale(
        **sale_data.model_dump(exclude={"item"}, exclude_none=True),
        kind="supplier",
        supplier_id=sale_data.item.supplier_id,
        gold_quote_at=datetime.fromisoformat(quote["fetched_at"]),
    )
    db.add(sale)
    try:
        await db.flush()

        sale_stock = SaleStock(
            sale_id=sale.id,
            supplier_id=sale_data.item.supplier_id,
            gold_purity_id=sale_data.item.gold_purity_id,
            weight=sale_data.item.weight,
            gold_price_per_gram=price_per_gram(quote, purity),
            gold_charge_in_grams=sale_data.item.gold_charge_in_grams,
            making_charge=sale_data.item.making_charge,
        )
        db.add(sale_stock)
        await db.flush()

        balance = await db.scalar(
            select(InventoryBalance)
            .where(
                InventoryBalance.purity_id == sale_data.item.gold_purity_id,
                InventoryBalance.location_id == sale.location_id,
                InventoryBalance.placement == "factory",
            )
            .with_for_update()
        )
        if balance is None:
            raise ValueError("No factory inventory balance found for this location and purity")

        weight = Decimal(str(sale_data.item.weight))
        if balance.total_weight < weight:
            raise ValueError("Insufficient factory inventory weight")
        sale_stock.cost_usd = (
            (balance.cost_usd * weight / balance.total_weight).quantize(Decimal("0.0001"))
            if balance.cost_usd is not None
            else None
        )
        if balance.cost_usd is not None:
            balance.cost_usd -= sale_stock.cost_usd
        updated_balance = InventoryBalanceUpdate(total_weight=balance.total_weight - weight)
        await inventory_balance_update(db, balance, updated_balance)
        await post_entry(
            db,
            supplier_id=sale_data.item.supplier_id,
            purity_id=sale_data.item.gold_purity_id,
            gold_grams=-Decimal(str(sale_data.item.gold_charge_in_grams)),
            making_usd=-Decimal(str(sale_data.item.making_charge)),
            source_key=f"sale:{sale.id}",
            kind="sale",
            created_by=sale.created_by,
            sale_id=sale.id,
        )
        await db.commit()
    except Exception:
        await db.rollback()
        raise
    await db.refresh(sale)
    return sale


async def get_sale(
    db: AsyncSession,
    sale_id: int,
) -> Sale | None:
    return await db.scalar(
        select(Sale).where(
            Sale.id == sale_id,
        )
    )


def _sale_piece_details():
    # Read the linked piece even if it moved after the sale. SaleItem scopes the history.
    inventory = InventoryItem.__table__
    return (
        select(
            SaleItem,
            inventory.c.barcode,
            func.coalesce(PurchaseItem.weight, ProductionPiece.weight).label("weight"),
            Product.name,
            Product.sku,
            GoldPurity.karat,
        )
        .select_from(SaleItem)
        .join(inventory, inventory.c.id == SaleItem.inventory_item_id)
        .outerjoin(PurchaseItem, PurchaseItem.id == inventory.c.purchase_item_id)
        .outerjoin(ProductionPiece, ProductionPiece.id == inventory.c.production_piece_id)
        .outerjoin(
            Product,
            Product.id == func.coalesce(PurchaseItem.product_id, ProductionPiece.product_id),
        )
        .outerjoin(GoldPurity, GoldPurity.id == Product.purity_id)
    )


def sale_contains_item(query: str):
    pieces = _sale_piece_details()
    columns = pieces.selected_columns
    return (
        pieces.with_only_columns(SaleItem.id)
        .where(SaleItem.sale_id == Sale.id, item_matches(query, columns.weight, columns.barcode))
        .correlate(Sale)
        .exists()
    )


async def get_sale_items(
    db: AsyncSession,
    sale_id: int,
) -> list[SaleItemResponse]:
    result = await db.execute(
        _sale_piece_details().where(SaleItem.sale_id == sale_id).order_by(SaleItem.id)
    )
    return [
        SaleItemResponse.model_validate(line).model_copy(
            update=dict(barcode=barcode, weight=weight, product_name=name, sku=sku, karat=karat)
        )
        for line, barcode, weight, name, sku, karat in result
    ]


async def get_stock_sale(
    db: AsyncSession,
    sale_id: int,
) -> SaleStock:
    return await db.scalar(
        select(SaleStock).where(
            SaleStock.sale_id == sale_id,
        )
    )
