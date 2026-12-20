from datetime import UTC, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, model_validator

from app.schemas.placement import Placement, default_placement


class PurchaseLineCreate(BaseModel):
    image_url: HttpUrl | None = Field(default=None, max_length=2048)
    supplier_id: int
    product_id: int
    weight: Decimal = Field(gt=0, decimal_places=3, max_digits=12)
    photo_token: str | None = Field(default=None, pattern=r"^[a-f0-9]{32}$")
    making_charge: Decimal = Field(
        ge=0, decimal_places=2, max_digits=14, description="Making charge in USD per physical gram"
    )


class PurchaseCreate(BaseModel):
    supplier_id: int
    invoice_number: str | None = Field(default=None, max_length=50)
    notes: str | None = Field(default=None, max_length=200)
    created_by: int | None = None
    created_at: datetime | None = Field(default_factory=lambda: datetime.now(UTC))
    location_id: int
    total_gold_charge_grams: Decimal = Field(gt=0, decimal_places=3, max_digits=14)
    items: list[PurchaseLineCreate] = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def one_supplier_per_invoice(self):
        if any(line.supplier_id != self.supplier_id for line in self.items):
            raise ValueError("A purchase invoice must have exactly one supplier")
        return self


class PurchaseStockItemCreate(BaseModel):
    making_charge: Decimal = Field(default=Decimal("0"), ge=0, decimal_places=2, max_digits=14)
    product_id: int
    stock_for: Literal["factory", "showroom"]
    weight: Decimal = Field(gt=0, decimal_places=3, max_digits=12)
    cost_per_gram: Decimal = Field(ge=0, decimal_places=4, max_digits=14)


class PurchaseStockCreate(BaseModel):
    supplier_id: int
    invoice_number: str | None = Field(default=None, max_length=50)
    notes: str | None = Field(default=None, max_length=200)
    created_by: int | None = None
    created_at: datetime | None = Field(default_factory=lambda: datetime.now(UTC))
    location_id: int
    item: PurchaseStockItemCreate


class PurchaseUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    invoice_number: str | None = Field(default=None, max_length=50)
    notes: str | None = Field(default=None, max_length=200)


class PurchaseVoid(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    reason: str = Field(min_length=1, max_length=500)


class PurchaseItemUpdate(BaseModel):
    supplier_id: int | None = None
    purchase_id: int | None = None
    product_id: int | None = None
    weight: Decimal | None = None
    gold_price_per_gram: Decimal | None = None
    gold_charge_in_grams: Decimal | None = None
    making_charge: Decimal | None = None


class PurchaseStockUpdate(BaseModel):
    purchase_id: int | None = None
    product_id: int | None = None
    stock_for: str | None = Field(default=None, min_length=1, max_length=50)
    weight: Decimal | None = None
    cost_per_gram: Decimal | None = None


class PurchaseStockResponse(BaseModel):
    gold_price_per_gram: Decimal | None = None
    model_config = ConfigDict(from_attributes=True)

    id: int
    purchase_id: int
    product_id: int
    stock_for: str
    weight: Decimal
    cost_per_gram: Decimal


class PurchaseResponse(BaseModel):
    market_ounce_usd: Decimal | None = None
    ounce_adjustment_usd: Decimal | None = None
    applied_ounce_usd: Decimal | None = None
    model_config = ConfigDict(from_attributes=True)

    id: int
    invoice_number: str | None
    notes: str | None
    created_by: int
    created_at: datetime
    location_id: int
    source: str
    gold_quote_at: datetime | None = None
    supplier_id: int | None
    total_gold_charge_grams: Decimal | None
    gold_debt_24k: Decimal | None
    paid_usd: Decimal | None
    voided_at: datetime | None = None
    voided_by: int | None = None
    void_reason: str | None = None


class PurchaseItemResponse(BaseModel):
    barcode: str | None = None
    product_name: str | None = None
    sku: str | None = None
    karat: int | None = None
    gold_charge_24k: Decimal | None = None
    model_config = ConfigDict(from_attributes=True)

    id: int
    supplier_id: int
    purchase_id: int
    product_id: int
    weight: Decimal
    gold_price_per_gram: Decimal
    gold_charge_in_grams: Decimal
    making_charge: Decimal


class CustomerBulkPurchaseCreate(BaseModel):
    location_id: int = Field(gt=0)
    invoice_number: str | None = Field(default=None, max_length=50)
    notes: str | None = Field(default=None, max_length=200)
    product_id: int = Field(gt=0)
    placement: Placement = Field(default_factory=default_placement)
    weight: Decimal = Field(gt=0, decimal_places=3, max_digits=12)
    paid_usd: Decimal = Field(ge=0, decimal_places=2, max_digits=14)
