from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal

from fastapi import HTTPException
from sqlalchemy import and_, case, func, select, true, union_all
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.report_period import day_bounds, month_bounds
from app.models import GoldPurity, Location, Product
from app.models.cashLedger import CashEntry
from app.models.factory import FactoryWeightLine
from app.models.inventoryItem import InventoryItem
from app.models.inventoryServicing import ServiceSale
from app.models.itemReturn import ItemReturn
from app.models.operations import InternalInvoiceLine, ProductionPiece
from app.models.purchase import Purchase
from app.models.purchaseItem import PurchaseItem
from app.models.saleItem import SaleItem
from app.models.sales import Sale
from app.models.saleStock import SaleStock
from app.models.supplierLedger import SupplierLedgerEntry
from app.services.gold_conversion import GRAMS_PER_OUNCE, REFERENCE_PURITY_PERCENT


async def monthly_profit_service(
    db: AsyncSession,
    month: str,
    location_id: int | None = None,
) -> dict[str, object]:
    try:
        start, end = month_bounds(month)
    except (ValueError, OverflowError) as error:
        raise HTTPException(422, "Invalid reporting month") from error
    return {"month": month, **await _profit_service(db, start, end, location_id)}


async def daily_profit_service(
    db: AsyncSession,
    day: date,
    location_id: int | None = None,
) -> dict[str, object]:
    try:
        start, end = day_bounds(day)
    except (ValueError, OverflowError) as error:
        raise HTTPException(422, "Invalid reporting day") from error
    return {"day": day, **await _profit_service(db, start, end, location_id)}


async def _profit_service(
    db: AsyncSession,
    start: datetime,
    end: datetime,
    location_id: int | None,
) -> dict[str, object]:
    if location_id is not None and await db.get(Location, location_id) is None:
        raise HTTPException(404, "Location not found")

    # Internal supply records 24K-equivalent grams and an allocated USD making total.
    # Older sales without an ounce snapshot still have their sale-time purity rate.
    catalog_factor = case(
        (GoldPurity.karat == 24, 1), else_=GoldPurity.purity / REFERENCE_PURITY_PERCENT
    )
    purity_factor = func.coalesce(
        func.nullif(ProductionPiece.valuation_factor, 0),
        func.nullif(PurchaseItem.valuation_factor, 0),
        func.nullif(catalog_factor, 0),
    )
    sale_price_24k = func.coalesce(
        Sale.applied_ounce_usd / GRAMS_PER_OUNCE,
        SaleItem.gold_price_per_gram / purity_factor,
    )
    supplier_acquisition = and_(PurchaseItem.id.is_not(None), InternalInvoiceLine.id.is_(None))
    purchase_gold = PurchaseItem.gold_charge_in_grams * SaleItem.gold_price_per_gram
    supplied_gold_24k = func.coalesce(InternalInvoiceLine.gold_24k, ProductionPiece.gold_charge_24k)
    gold = case(
        (supplier_acquisition, purchase_gold),
        else_=supplied_gold_24k * sale_price_24k,
    )
    making = case(
        (supplier_acquisition, PurchaseItem.weight * PurchaseItem.making_charge),
        else_=func.coalesce(InternalInvoiceLine.making_usd, ProductionPiece.making_charge),
    )
    customer_items = (
        select(
            SaleItem.id,
            Sale.location_id,
            Sale.created_at,
            SaleItem.sell_price,
            gold.label("gold"),
            making.label("making"),
        )
        .select_from(SaleItem)
        .join(Sale, Sale.id == SaleItem.sale_id)
        .join(InventoryItem, InventoryItem.id == SaleItem.inventory_item_id)
        .outerjoin(PurchaseItem, PurchaseItem.id == InventoryItem.purchase_item_id)
        .outerjoin(ProductionPiece, ProductionPiece.id == InventoryItem.production_piece_id)
        .outerjoin(
            Product,
            Product.id == func.coalesce(PurchaseItem.product_id, ProductionPiece.product_id),
        )
        .outerjoin(GoldPurity, GoldPurity.id == Product.purity_id)
        .outerjoin(
            InternalInvoiceLine,
            and_(
                InternalInvoiceLine.invoice_id == InventoryItem.acquisition_internal_id,
                InternalInvoiceLine.inventory_item_id == InventoryItem.id,
            ),
        )
        .where(Sale.kind == "customer")
        .subquery()
    )
    sold = select(
        func.count(customer_items.c.id).label("sold_count"),
        func.coalesce(func.sum(customer_items.c.sell_price), 0).label("sales"),
        func.coalesce(func.sum(customer_items.c.gold), 0).label("gold"),
        func.coalesce(func.sum(customer_items.c.making), 0).label("making"),
    ).where(customer_items.c.created_at >= start, customer_items.c.created_at < end)
    returns = (
        select(
            func.count(ItemReturn.id).label("returned_count"),
            func.coalesce(func.sum(ItemReturn.refund_usd), 0).label("refunds"),
            func.coalesce(
                func.sum(customer_items.c.gold + customer_items.c.making),
                0,
            ).label("restored"),
        )
        .select_from(ItemReturn)
        .join(customer_items, customer_items.c.id == ItemReturn.sale_item_id)
        .where(ItemReturn.created_at >= start, ItemReturn.created_at < end)
    )
    expenses = select(func.coalesce(-func.sum(CashEntry.amount_usd), 0)).where(
        CashEntry.kind == "expense", CashEntry.created_at >= start, CashEntry.created_at < end
    )
    supplier = (
        select(
            SaleStock.gold_purity_id.label("purity_id"),
            func.sum(SaleStock.weight).label("weight_grams"),
            func.sum(SaleStock.gold_charge_in_grams).label("settlement_grams"),
            func.sum(SaleStock.making_charge).label("making_usd"),
        )
        .join(Sale, Sale.id == SaleStock.sale_id)
        .where(Sale.created_at >= start, Sale.created_at < end)
        .group_by(SaleStock.gold_purity_id)
        .order_by(SaleStock.gold_purity_id)
    )
    purchase_posted_at = case(
        (SupplierLedgerEntry.kind == "purchase", Purchase.created_at),
        else_=SupplierLedgerEntry.created_at,
    )
    supplier_purchases = (
        select(
            SupplierLedgerEntry.purity_id,
            func.sum(SupplierLedgerEntry.gold_grams).label("gold_grams"),
            func.sum(SupplierLedgerEntry.making_usd).label("making_usd"),
        )
        .join(Purchase, Purchase.id == SupplierLedgerEntry.purchase_id)
        .where(
            SupplierLedgerEntry.kind.in_(("purchase", "reversal")),
            purchase_posted_at >= start,
            purchase_posted_at < end,
        )
        .group_by(SupplierLedgerEntry.purity_id)
        .order_by(SupplierLedgerEntry.purity_id)
    )
    service_revenue = select(func.coalesce(func.sum(ServiceSale.amount_usd), 0)).where(
        ServiceSale.created_at >= start, ServiceSale.created_at < end
    )
    service_count = select(func.count(ServiceSale.id)).where(
        ServiceSale.created_at >= start, ServiceSale.created_at < end
    )
    if location_id is not None:
        service_revenue = service_revenue.where(ServiceSale.location_id == location_id)
        service_count = service_count.where(ServiceSale.location_id == location_id)
        sold = sold.where(customer_items.c.location_id == location_id)
        # Attribute a return to the original sale location for margin reporting.
        returns = returns.where(customer_items.c.location_id == location_id)
        expenses = expenses.where(CashEntry.location_id == location_id)
        supplier = supplier.where(Sale.location_id == location_id)
        supplier_purchases = supplier_purchases.where(Purchase.location_id == location_id)
    weight_trades = (
        select(
            FactoryWeightLine.purity_id,
            FactoryWeightLine.weight,
            FactoryWeightLine.gold_24k,
            FactoryWeightLine.making_usd,
        )
        .join(Sale, Sale.id == FactoryWeightLine.sale_id)
        .where(Sale.created_at >= start, Sale.created_at < end)
    )
    if location_id is not None:
        weight_trades = weight_trades.where(Sale.location_id == location_id)
    trades = union_all(supplier, weight_trades).subquery()
    supplier = (
        select(
            trades.c.purity_id,
            func.sum(trades.c.weight_grams).label("weight_grams"),
            func.sum(trades.c.settlement_grams).label("settlement_grams"),
            func.sum(trades.c.making_usd).label("making_usd"),
        )
        .group_by(trades.c.purity_id)
        .order_by(trades.c.purity_id)
    )
    sold, returns = sold.subquery(), returns.subquery()
    # One statement provides a consistent snapshot for all customer profit totals.
    row = (
        (
            await db.execute(
                select(
                    sold,
                    returns,
                    expenses.scalar_subquery().label("expenses"),
                    service_revenue.scalar_subquery().label("services"),
                    service_count.scalar_subquery().label("service_count"),
                )
                .select_from(sold)
                .join(returns, true())
            )
        )
        .mappings()
        .one()
    )

    def money(value):
        return Decimal(value).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    revenue, refunded = money(row["sales"]), money(row["refunds"])
    gold_value, making, restored = map(money, (row["gold"], row["making"], row["restored"]))
    cost = money(row["gold"] + row["making"] - row["restored"])
    service_income = money(row["services"])
    gross = revenue - refunded - cost + service_income
    expense = money(row["expenses"])
    return dict(
        timezone=settings.report_timezone,
        location_id=location_id,
        service_sales_usd=service_income,
        service_sales_count=row["service_count"],
        customer_sales_count=row["sold_count"],
        returned_items_count=row["returned_count"],
        sales_usd=revenue,
        refunds_usd=refunded,
        net_sales_usd=revenue - refunded,
        gold_value_usd=gold_value,
        making_cost_usd=making,
        restored_cost_usd=restored,
        net_cost_usd=cost,
        gross_profit_usd=gross,
        expenses_usd=expense,
        net_profit_usd=gross - expense,
        supplier_sales=(await db.execute(supplier)).mappings().all(),
        supplier_purchases=(await db.execute(supplier_purchases)).mappings().all(),
    )
