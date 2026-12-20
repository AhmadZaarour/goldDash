import re
from decimal import Decimal

from sqlalchemy import or_

from app.models.goldPurities import GoldPurity
from app.models.product import Product


def item_matches(query, weight, barcode=None):
    matches = [
        Product.name.icontains(query, autoescape=True),
        Product.sku.icontains(query, autoescape=True),
        GoldPurity.name.icontains(query, autoescape=True),
    ]
    if barcode is not None:
        matches.append(barcode.icontains(query, autoescape=True))
    if grams := re.fullmatch(r"(\d+(?:[.,٫]\d+)?)\s*(?:g|غ)?", query, re.IGNORECASE):
        matches.append(weight == Decimal(grams[1].replace(",", ".").replace("٫", ".")))
    if karat := re.fullmatch(r"(\d{1,2})\s*k", query, re.IGNORECASE):
        matches.append(GoldPurity.karat == int(karat[1]))
    return or_(*matches)
