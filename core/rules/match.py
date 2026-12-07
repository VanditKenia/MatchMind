"""3-way match: invoice vs PO vs GRN. Pure function; tolerances come from Settings."""

from decimal import Decimal

from core.config import Settings, settings
from core.models import ExceptionCode as C
from core.models import (
    ExtractedInvoice,
    Finding,
    LineItem,
    PoData,
    PoLineData,
    RuleContext,
)
from core.money import q2
from core.rules.base import finding

# Prior invoices in these states do not consume PO quantity.
NON_CONSUMING = {"BLOCKED", "REJECTED"}


def find_po_line(line: LineItem, po: PoData) -> PoLineData | None:
    """Match by description first, then by line number."""
    desc = line.description.strip().casefold()
    for pl in po.lines:
        if pl.description.strip().casefold() == desc:
            return pl
    return next((pl for pl in po.lines if pl.line_no == line.line_no), None)


def check_match(inv: ExtractedInvoice, ctx: RuleContext, cfg: Settings = settings) -> list[Finding]:
    out: list[Finding] = []
    po = ctx.po
    if po is None:
        out.append(
            finding(
                C.PO_NOT_FOUND,
                f"PO {inv.po_number or '(none on invoice)'} not found",
                expected="a PO on file",
                actual=inv.po_number,
            )
        )
    else:
        out += _po_header_checks(inv, ctx, po)
        out += _line_checks(inv, ctx, po, cfg)
    out += _total_check(inv, cfg)
    return out


def _po_header_checks(inv: ExtractedInvoice, ctx: RuleContext, po: PoData) -> list[Finding]:
    out: list[Finding] = []
    if po.status == "CLOSED":
        out.append(
            finding(C.PO_CLOSED, f"PO {po.po_number} is closed", expected="OPEN", actual=po.status)
        )
    if ctx.vendor is not None and po.vendor_id != ctx.vendor.id:
        out.append(
            finding(
                C.VENDOR_MISMATCH,
                f"PO {po.po_number} belongs to vendor {po.vendor_id}, "
                f"invoice is from {ctx.vendor.id}",
                expected=po.vendor_id,
                actual=ctx.vendor.id,
            )
        )
    if inv.currency != po.currency:
        out.append(
            finding(
                C.CURRENCY_MISMATCH,
                f"Invoice currency {inv.currency} vs PO currency {po.currency}",
                expected=po.currency,
                actual=inv.currency,
            )
        )
    return out


def _line_checks(
    inv: ExtractedInvoice, ctx: RuleContext, po: PoData, cfg: Settings
) -> list[Finding]:
    out: list[Finding] = []
    active = [
        p for p in ctx.priors if p.po_number == po.po_number and p.status not in NON_CONSUMING
    ]
    zero = Decimal(0)
    for line in inv.line_items:
        pl = find_po_line(line, po)
        if pl is None:
            continue
        diff = abs(line.unit_price - pl.unit_price)
        pct = diff / pl.unit_price * 100 if pl.unit_price else Decimal("Infinity")
        # passes if within the % tolerance OR the absolute tolerance
        if pct > cfg.price_tolerance_pct and diff > cfg.price_tolerance_abs:
            out.append(
                finding(
                    C.PRICE_VARIANCE,
                    f"Unit price {line.unit_price} vs PO {pl.unit_price} ({q2(pct)}%; "
                    f"tolerance {cfg.price_tolerance_pct}% or {cfg.price_tolerance_abs})",
                    line.line_no,
                    str(pl.unit_price),
                    str(line.unit_price),
                )
            )
        received = sum((g.received.get(pl.line_no, zero) for g in ctx.grns), zero)
        if line.quantity > received:  # GRN-to-date, per DECISIONS.md
            out.append(
                finding(
                    C.QTY_EXCEEDS_RECEIPT,
                    f"Invoiced qty {line.quantity} exceeds received qty {received}",
                    line.line_no,
                    str(received),
                    str(line.quantity),
                )
            )
        cumulative = sum((p.line_qty.get(pl.line_no, zero) for p in active), zero) + line.quantity
        if cumulative > pl.quantity:
            out.append(
                finding(
                    C.QTY_EXCEEDS_PO,
                    f"Cumulative invoiced qty {cumulative} exceeds PO qty {pl.quantity}",
                    line.line_no,
                    str(pl.quantity),
                    str(cumulative),
                )
            )
    return out


def _total_check(inv: ExtractedInvoice, cfg: Settings) -> list[Finding]:
    # A total the extractor could not read is a placeholder with confidence exactly 0 (see
    # extract._fill_unreadable). Comparing it to the lines would only add a bogus mismatch on top
    # of the LOW_EXTRACTION_CONFIDENCE finding that already says the field is unreliable.
    if any(c.field == "total" and c.confidence == 0 for c in inv.confidences):
        return []
    computed = sum((ln.amount for ln in inv.line_items), Decimal(0)) + sum(
        (t.amount for t in inv.taxes), Decimal(0)
    )
    if abs(computed - inv.total) > cfg.total_tolerance_abs:
        return [
            finding(
                C.TOTAL_MISMATCH,
                f"Lines + tax = {q2(computed)} but invoice total is {inv.total}",
                expected=str(q2(computed)),
                actual=str(inv.total),
            )
        ]
    return []
