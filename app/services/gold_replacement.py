from decimal import Decimal

from sqlalchemy import func, literal, select, union_all
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import GoldPurity, InventoryItem, ItemReturn, Product, Purchase, PurchaseItem, Sale
from app.models.operations import ProductionPiece
from app.models.purchaseStock import PurchaseStock
from app.models.saleItem import SaleItem
from app.services.gold_conversion import grams24, purchase_factor


async def gold_replacement(db: AsyncSession, location_id: int | None) -> dict[str, str]:
    # A historic sale keeps its physical gold weight even if the piece moved afterwards.
    inventory = InventoryItem.__table__
    sold = (
        select(
            Product.purity_id,
            (-func.sum(func.coalesce(PurchaseItem.weight, ProductionPiece.weight))).label("sold"),
            literal(0).label("purchased"),
        )
        .select_from(SaleItem)
        .join(Sale, Sale.id == SaleItem.sale_id)
        .join(inventory, inventory.c.id == SaleItem.inventory_item_id)
        .outerjoin(PurchaseItem, PurchaseItem.id == inventory.c.purchase_item_id)
        .outerjoin(ProductionPiece, ProductionPiece.id == inventory.c.production_piece_id)
        .join(
            Product,
            Product.id == func.coalesce(PurchaseItem.product_id, ProductionPiece.product_id),
        )
        .outerjoin(ItemReturn, ItemReturn.sale_item_id == SaleItem.id)
        .where(Sale.kind == "customer", ItemReturn.id.is_(None))
        .group_by(Product.purity_id)
    )
    purchased = (
        select(Product.purity_id, literal(0), func.sum(PurchaseStock.weight))
        .select_from(PurchaseStock)
        .join(Purchase, Purchase.id == PurchaseStock.purchase_id)
        .join(Product, Product.id == PurchaseStock.product_id)
        .where(Purchase.source == "customer", Purchase.voided_at.is_(None))
        .group_by(Product.purity_id)
    )
    if location_id is not None:
        sold = sold.where(Sale.location_id == location_id)
        purchased = purchased.where(Purchase.location_id == location_id)
    totals = union_all(sold, purchased).subquery()
    rows = await db.execute(
        select(GoldPurity, totals.c.sold, totals.c.purchased).join(
            totals, totals.c.purity_id == GoldPurity.id
        )
    )
    sold_equivalent = purchased_equivalent = Decimal(0)
    for purity, sold_weight, purchased_weight in rows:
        factor = purchase_factor(purity)
        sold_equivalent += sold_weight * factor
        purchased_equivalent += purchased_weight * factor

    # Convert the totals once so splitting a trade into pieces does not add rounding differences.
    sold_24k = grams24(sold_equivalent, Decimal(1)) or Decimal("0.000")
    purchased_24k = grams24(purchased_equivalent, Decimal(1))
    return {
        "sold_24k": str(sold_24k),
        "purchased_24k": str(purchased_24k),
        "balance_24k": str(sold_24k + purchased_24k),
    }
