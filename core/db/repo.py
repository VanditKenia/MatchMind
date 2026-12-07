"""Read helpers that turn DB rows into rule inputs."""

from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from core.db import models as m
from core.models import (
    ExtractedInvoice,
    GrnData,
    PoData,
    PoLineData,
    PriorInvoice,
    RuleContext,
    VendorData,
)
from core.rules.match import find_po_line


def find_vendor(s: Session, inv: ExtractedInvoice) -> VendorData | None:
    """By GSTIN first, then exact name (a corrupted GSTIN must still find its vendor)."""
    row = None
    if inv.vendor_gstin:
        row = s.scalar(select(m.Vendor).where(m.Vendor.gstin == inv.vendor_gstin))
    if row is None:
        row = s.scalar(
            select(m.Vendor).where(func.lower(m.Vendor.name) == inv.vendor_name.strip().lower())
        )
    return None if row is None else VendorData.model_validate(row, from_attributes=True)


def load_po(s: Session, po_number: str | None) -> PoData | None:
    po = s.get(m.PurchaseOrder, po_number) if po_number else None
    if po is None:
        return None
    lines = s.scalars(
        select(m.PoLine).where(m.PoLine.po_number == po.po_number).order_by(m.PoLine.line_no)
    )
    return PoData(
        po_number=po.po_number,
        vendor_id=po.vendor_id,
        currency=po.currency or "",
        status=po.status or "OPEN",
        lines=[
            PoLineData(
                line_no=ln.line_no,
                description=ln.description or "",
                hsn_sac=ln.hsn_sac,
                quantity=ln.quantity,
                unit_price=ln.unit_price,
            )
            for ln in lines
        ],
    )


def load_grns(s: Session, po_number: str | None) -> list[GrnData]:
    out = []
    for g in s.scalars(select(m.GoodsReceipt).where(m.GoodsReceipt.po_number == po_number)):
        lines = s.scalars(select(m.GrnLine).where(m.GrnLine.grn_number == g.grn_number))
        out.append(
            GrnData(
                grn_number=g.grn_number,
                po_number=g.po_number or "",
                received={ln.po_line_no: ln.quantity_received for ln in lines},
            )
        )
    return out


def load_context(
    s: Session,
    inv: ExtractedInvoice,
    file_sha256: str | None = None,
    priors: list[PriorInvoice] | None = None,
) -> RuleContext:
    return RuleContext(
        vendor=find_vendor(s, inv),
        po=load_po(s, inv.po_number),
        grns=load_grns(s, inv.po_number),
        priors=priors or [],
        file_sha256=file_sha256,
    )


def to_prior(
    inv: ExtractedInvoice,
    inv_id: str,
    ctx: RuleContext,
    status: str,
) -> PriorInvoice:
    """Summarise a processed invoice for later duplicate / cumulative-quantity checks."""
    qty: dict[int, Decimal] = {}
    for ln in inv.line_items:
        pl = find_po_line(ln, ctx.po) if ctx.po else None
        if pl is not None:
            qty[pl.line_no] = qty.get(pl.line_no, Decimal(0)) + ln.quantity
    return PriorInvoice(
        id=inv_id,
        vendor_id=ctx.vendor.id if ctx.vendor else None,
        invoice_number=inv.invoice_number,
        invoice_date=inv.invoice_date,
        total=inv.total,
        po_number=inv.po_number,
        file_sha256=ctx.file_sha256,
        status=status,
        line_qty=qty,
    )
