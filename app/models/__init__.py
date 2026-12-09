"""Register every mapped table for application startup and Alembic."""

from app.models.cashLedger import CashEntry, CashReconciliation
from app.models.categories import Category
from app.models.customers import Customer
from app.models.factory import FactoryWeightLine, FinishedGoldLot
from app.models.goldPriceSettings import GoldPriceSettings
from app.models.goldPurities import GoldPurity
from app.models.inventoryBalance import InventoryBalance
from app.models.inventoryItem import InventoryItem
from app.models.inventoryMovement import InventoryMovement
from app.models.inventoryServicing import InventoryService, ServiceSale
from app.models.inventoryStock import InventoryStock
from app.models.itemReturn import ItemReturn
from app.models.location import Location, LocationSettings
from app.models.operationReceipt import OperationReceipt
from app.models.operations import (
    InternalInvoice,
    InternalInvoiceLine,
    InternalPayment,
    OperationDocument,
    ProductionBatch,
    ProductionPiece,
)
from app.models.photoUpload import PhotoUpload
from app.models.product import Product
from app.models.purchase import Purchase
from app.models.purchaseBook import PurchaseBook
from app.models.purchaseItem import PurchaseItem
from app.models.purchaseStock import PurchaseStock
from app.models.saleBook import SaleBook
from app.models.saleItem import SaleItem
from app.models.sales import Sale
from app.models.saleStock import SaleStock
from app.models.stockTransfer import StockTransferRecord
from app.models.supplierLedger import SupplierLedgerEntry
from app.models.suppliers import Supplier
from app.models.user import User, UserRole
from app.models.workspaceDeletion import WorkspaceDeletion

__all__ = [
    "FactoryWeightLine",
    "FinishedGoldLot",
    "OperationDocument",
    "ProductionBatch",
    "ProductionPiece",
    "InternalInvoice",
    "InternalInvoiceLine",
    "InternalPayment",
    "PhotoUpload",
    "OperationReceipt",
    "CashEntry",
    "CashReconciliation",
    "ItemReturn",
    "StockTransferRecord",
    "SupplierLedgerEntry",
    "Category",
    "Customer",
    "GoldPurity",
    "GoldPriceSettings",
    "InventoryBalance",
    "InventoryItem",
    "InventoryMovement",
    "InventoryService",
    "ServiceSale",
    "InventoryStock",
    "Location",
    "LocationSettings",
    "Product",
    "Purchase",
    "PurchaseBook",
    "PurchaseItem",
    "PurchaseStock",
    "SaleBook",
    "SaleItem",
    "SaleStock",
    "Sale",
    "Supplier",
    "User",
    "UserRole",
    "WorkspaceDeletion",
]
