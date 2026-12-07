"""Purchase-order tools: lookup, search (suggest only), and the 3-way match wrapper."""

from decimal import Decimal
from typing import Any

from sqlalchemy import select

from core.db import models as m
from core.db.repo import load_grns, load_po, lookup_vendor
from core.models import PoData, RuleContext
from core.money import q2
from core.rules.match import check_match
from core.tools.context import ToolContext, jsonable

MAX_CANDIDATES = 5


def po_total(po: PoData) -> Decimal:
    """Lines plus tax: comparable to an invoice total."""
    return q2(
        sum(
            (
                ln.quantity * ln.unit_price * (1 + (ln.tax_rate_pct or Decimal(0)) / 100)
                for ln in po.lines
            ),
            Decimal(0),
        )
    )


def get_purchase_order(ctx: ToolContext, po_number: str) -> Any:
    po = load_po(ctx.session, po_number)
    if po is None:
        return None
    return {**jsonable(po), "total": str(po_total(po))}


def search_purchase_orders(
    ctx: ToolContext,
    total_min: float,
    total_max: float,
    vendor_name: str | None = None,
    vendor_gstin: str | None = None,
) -> Any:
    """Candidate POs for an invoice with no (or an unknown) PO number. Suggestion only."""
    lo, hi = Decimal(str(total_min)), Decimal(str(total_max))
    if lo > hi:
        raise ValueError("total_min must be <= total_max")
    vendor = lookup_vendor(ctx.session, vendor_name, vendor_gstin)
    mid = (lo + hi) / 2
    out: list[dict[str, Any]] = []
    # shortcut: scans every PO; add a vendor/date index when the PO table is large
    for po_number in ctx.session.scalars(select(m.PurchaseOrder.po_number)):
        po = load_po(ctx.session, po_number)
        if po is None:
            continue
        total = po_total(po)
        if not lo <= total <= hi:
            continue
        vendor_match = 1.0 if vendor and po.vendor_id == vendor.id else 0.0
        closeness = max(0.0, 1.0 - float(abs(total - mid) / mid)) if mid else 0.0
        out.append(
            {
                "po_number": po.po_number,
                "vendor_id": po.vendor_id,
                "status": po.status,
                "currency": po.currency,
                "total": str(total),
                "line_count": len(po.lines),
                "score": round(0.6 * vendor_match + 0.4 * closeness, 3),
            }
        )
    out.sort(key=lambda c: (-c["score"], c["po_number"]))
    return out[:MAX_CANDIDATES]


def run_three_way_match(ctx: ToolContext, invoice_id: str, po_number: str) -> Any:
    """Advisory match of this invoice against any PO. The final result always uses the PO
    number printed on the invoice; asking about another PO never links it."""
    ctx.own(invoice_id)
    po = load_po(ctx.session, po_number)
    base = ctx.rule_context()
    rc = RuleContext(
        vendor=base.vendor,
        po=po,
        grns=load_grns(ctx.session, po_number),
        priors=ctx.priors,
        file_sha256=None,
    )
    findings = check_match(ctx.invoice, rc, ctx.cfg)
    return {"po_found": po is not None, "findings": jsonable(findings)}
