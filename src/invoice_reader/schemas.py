"""Pydantic v2 invoice schema, plus the normalisers that make LLM/OCR output consistent."""
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Annotated, Any, Optional

from pydantic import BaseModel, BeforeValidator, Field

# --- normalisers -------------------------------------------------------------

# Day-first before month-first: an ambiguous 03/04/2026 is read as 3 April.
_DATE_FORMATS = [
    "%Y-%m-%d", "%Y/%m/%d", "%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%m/%d/%Y",
    "%d/%m/%y", "%d-%m-%y", "%d %b %Y", "%d %B %Y", "%d-%b-%Y", "%d-%b-%y",
    "%b %d, %Y", "%B %d, %Y", "%b %d %Y", "%B %d %Y", "%d %b, %Y", "%d %B, %Y",
]

_CURRENCY_ALIASES = {
    "₹": "INR", "RS": "INR", "RS.": "INR", "RUPEE": "INR", "RUPEES": "INR",
    "$": "USD", "US$": "USD", "DOLLAR": "USD", "DOLLARS": "USD",
    "€": "EUR", "EURO": "EUR", "EUROS": "EUR",
    "£": "GBP", "POUND": "GBP", "POUNDS": "GBP",
    "¥": "JPY", "YEN": "JPY", "AED": "AED", "DIRHAM": "AED", "DIRHAMS": "AED",
    "SAR": "SAR", "RIYAL": "SAR", "RIYALS": "SAR",
}


def normalize_date(value: Any) -> Optional[str]:
    """Return YYYY-MM-DD; leave unrecognised strings untouched (the validator flags them)."""
    if value in (None, ""):
        return None
    if isinstance(value, (date, datetime)):
        return value.strftime("%Y-%m-%d")
    text = re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", str(value).strip())  # 1st -> 1
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return text


def normalize_currency(value: Any) -> Optional[str]:
    """Map symbols/names to ISO 4217; pass through 3-letter codes; else None."""
    if value in (None, ""):
        return None
    text = str(value).strip().upper()
    if text in _CURRENCY_ALIASES:
        return _CURRENCY_ALIASES[text]
    if re.fullmatch(r"[A-Z]{3}", text):
        return text
    return None


def to_decimal(value: Any) -> Optional[Decimal]:
    """Accept 1234.5, "1,234.50", "₹ 1,234.50", "(12.00)" -> Decimal; blank -> None."""
    if value in (None, ""):
        return None
    if isinstance(value, Decimal):
        return value
    if isinstance(value, (int, float)):
        return Decimal(str(value))
    text = str(value).strip()
    negative = text.startswith("(") and text.endswith(")")
    text = re.sub(r"[^\d.\-]", "", text)
    if text in ("", ".", "-"):
        return None
    try:
        number = Decimal(text)
    except InvalidOperation:
        return None
    return -number if negative else number


Money = Annotated[Optional[Decimal], BeforeValidator(to_decimal)]
IsoDate = Annotated[Optional[str], BeforeValidator(normalize_date)]
Currency = Annotated[Optional[str], BeforeValidator(normalize_currency)]

# --- models ------------------------------------------------------------------


class Vendor(BaseModel):
    name: str
    address: Optional[str] = None
    tax_id: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None


class Customer(BaseModel):
    name: Optional[str] = None
    address: Optional[str] = None
    tax_id: Optional[str] = None


class LineItem(BaseModel):
    description: Optional[str] = None
    quantity: Money = None
    unit_price: Money = None
    tax_rate: Money = Field(None, description="Percent, e.g. 18 for 18%")
    line_total: Money = Field(None, description="Line amount before tax")


class InvoiceData(BaseModel):
    """The fields the LLM extracts from SoMark Markdown."""

    vendor: Optional[Vendor] = None
    customer: Optional[Customer] = None
    invoice_number: Optional[str] = None
    invoice_date: IsoDate = Field(None, description="YYYY-MM-DD")
    due_date: IsoDate = Field(None, description="YYYY-MM-DD")
    po_number: Optional[str] = None
    currency: Currency = Field(None, description="ISO 4217 code, e.g. INR, USD, EUR")
    line_items: list[LineItem] = Field(default_factory=list)
    subtotal: Money = None
    tax_total: Money = None
    discount_total: Money = None
    grand_total: Money = None
    payment_terms: Optional[str] = None


class InvoiceExtractionResult(InvoiceData):
    """What the pipeline returns and writes to <filename>.json."""

    source_file: str
    parsed_at: datetime
    validation_warnings: list[str] = Field(default_factory=list)
    raw_markdown_path: Optional[str] = None
