from datetime import date
from decimal import Decimal

from pydantic import BaseModel


class SupplierTrade(BaseModel):
    purity_id: int
    weight_grams: Decimal
    settlement_grams: Decimal
    making_usd: Decimal


class SupplierPurchase(BaseModel):
    purity_id: int
    gold_grams: Decimal
    making_usd: Decimal


class ProfitTotals(BaseModel):
    timezone: str
    location_id: int | None
    service_sales_usd: Decimal
    service_sales_count: int
    customer_sales_count: int
    returned_items_count: int
    sales_usd: Decimal
    refunds_usd: Decimal
    net_sales_usd: Decimal
    gold_value_usd: Decimal
    making_cost_usd: Decimal
    restored_cost_usd: Decimal
    net_cost_usd: Decimal
    gross_profit_usd: Decimal
    expenses_usd: Decimal
    net_profit_usd: Decimal
    supplier_sales: list[SupplierTrade]
    supplier_purchases: list[SupplierPurchase]


class MonthlyProfit(ProfitTotals):
    month: str


class DailyProfit(ProfitTotals):
    day: date
