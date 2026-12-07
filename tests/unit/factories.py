"""Small builders so each rule test states only what it varies."""

from datetime import date
from decimal import Decimal as D
from typing import Any

from core.models import (
    ExtractedInvoice,
    GrnData,
    LineItem,
    PoData,
    PoLineData,
    PriorInvoice,
    RuleContext,
    TaxLine,
    VendorData,
)
from core.rules.gst import gstin_checksum


def gstin(state: str = "27") -> str:
    first14 = f"{state}ABCDE1234F1Z"
    return first14 + gstin_checksum(first14)


def line(n: int = 1, qty: str = "10", price: str = "1000.00", **kw: Any) -> LineItem:
    q, p = D(qty), D(price)
    base: dict[str, Any] = {
        "line_no": n,
        "description": f"Item {n}",
        "hsn_sac": "8544",
        "quantity": q,
        "unit_price": p,
        "amount": q * p,
        "tax_rate_pct": D(18),
    }
    return LineItem(**{**base, **kw})


def invoice(**kw: Any) -> ExtractedInvoice:
    """Intra-state (27 -> 27), one line of 10 x 1000, 18% GST as CGST+SGST 900 each."""
    base: dict[str, Any] = {
        "vendor_name": "Acme",
        "vendor_gstin": gstin("27"),
        "vendor_bank_account_last4": "1234",
        "invoice_number": "INV-1",
        "invoice_date": date(2026, 10, 1),
        "po_number": "PO-1",
        "currency": "INR",
        "place_of_supply_state_code": "27",
        "line_items": [line()],
        "subtotal": D("10000.00"),
        "taxes": [
            TaxLine(type="CGST", rate_pct=D(9), amount=D("900.00")),
            TaxLine(type="SGST", rate_pct=D(9), amount=D("900.00")),
        ],
        "total": D("11800.00"),
        "jurisdiction": "IN",
    }
    return ExtractedInvoice(**{**base, **kw})


def po(**kw: Any) -> PoData:
    base: dict[str, Any] = {
        "po_number": "PO-1",
        "vendor_id": "V1",
        "currency": "INR",
        "status": "OPEN",
        "lines": [
            PoLineData(line_no=1, description="Item 1", quantity=D(10), unit_price=D("1000.00"))
        ],
    }
    return PoData(**{**base, **kw})


def ctx(**kw: Any) -> RuleContext:
    base: dict[str, Any] = {
        "vendor": VendorData(id="V1", name="Acme", gstin=gstin("27"), bank_account_last4="1234"),
        "po": po(),
        "grns": [GrnData(grn_number="G1", po_number="PO-1", received={1: D(10)})],
    }
    return RuleContext(**{**base, **kw})


def prior(**kw: Any) -> PriorInvoice:
    base: dict[str, Any] = {
        "id": "P1",
        "vendor_id": "V1",
        "invoice_number": "INV-0",
        "invoice_date": date(2026, 10, 1),
        "total": D("11800.00"),
        "po_number": "PO-1",
        "status": "APPROVED",
    }
    return PriorInvoice(**{**base, **kw})
