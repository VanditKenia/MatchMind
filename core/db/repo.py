"""Read helpers that turn DB rows into rule inputs."""

import json
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from core.db import models as m
from core.models import (
    AgentStepRecord,
    ExtractedInvoice,
    Finding,
    GrnData,
    PoData,
    PoLineData,
    PriorInvoice,
    RuleContext,
    VendorData,
)
from core.rules.match import find_po_line


def lookup_vendor(s: Session, name: str | None, gstin: str | None) -> VendorData | None:
    """By GSTIN first, then exact name (a corrupted GSTIN must still find its vendor)."""
    row = None
    if gstin:
        row = s.scalar(select(m.Vendor).where(m.Vendor.gstin == gstin))
    if row is None and name:
        row = s.scalar(select(m.Vendor).where(func.lower(m.Vendor.name) == name.strip().lower()))
    return None if row is None else VendorData.model_validate(row, from_attributes=True)


def find_vendor(s: Session, inv: ExtractedInvoice) -> VendorData | None:
    return lookup_vendor(s, inv.vendor_name, inv.vendor_gstin)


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
                tax_rate_pct=ln.tax_rate_pct,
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


def load_priors(s: Session, exclude_id: str) -> list[PriorInvoice]:
    """Earlier processed invoices, for duplicate and cumulative-quantity checks.

    shortcut: re-derives each prior from extracted_json on every call (O(n) per invoice);
    cache or denormalise line quantities when volumes grow.
    """
    out: list[PriorInvoice] = []
    rows = s.scalars(select(m.Invoice).where(m.Invoice.extracted_json.is_not(None)))
    for row in rows:
        if row.id == exclude_id or not row.extracted_json:
            continue
        inv = ExtractedInvoice.model_validate_json(row.extracted_json)
        ctx = RuleContext(
            vendor=VendorData(id=row.vendor_id, name=inv.vendor_name) if row.vendor_id else None,
            po=load_po(s, inv.po_number),
            file_sha256=row.file_sha256,
        )
        out.append(to_prior(inv, row.id, ctx, row.status))
    return out


def insert_received(s: Session, invoice_id: str, file_path: str, sha256: str | None) -> None:
    now = datetime.now(UTC)
    s.add(
        m.Invoice(
            id=invoice_id,
            file_path=file_path,
            file_sha256=sha256,
            status="RECEIVED",
            created_at=now,
            updated_at=now,
        )
    )
    s.commit()


def sha_taken(s: Session, sha256: str) -> bool:
    return s.scalar(select(m.Invoice.id).where(m.Invoice.file_sha256 == sha256)) is not None


def save_result(
    s: Session,
    invoice_id: str,
    inv: ExtractedInvoice | None,
    ctx: RuleContext | None,
    status: str,
    findings: list[Finding],
    steps: list[AgentStepRecord],
    agent_summary: str | None,
    notes: str | None,
    from_status: str = "RECEIVED",
) -> None:
    row = s.get(m.Invoice, invoice_id)
    assert row is not None, "insert_received must run first"
    if inv is not None:
        row.vendor_id = ctx.vendor.id if ctx and ctx.vendor else None
        row.invoice_number = inv.invoice_number
        row.invoice_date = inv.invoice_date
        row.po_number = inv.po_number
        row.currency = inv.currency
        row.total = inv.total
        row.extracted_json = json.dumps(inv.model_dump(mode="json"))
    row.status = status
    s.add(  # every system transition after extraction is audited (SYSTEM_FLOW §3)
        m.AuditLog(
            invoice_id=invoice_id,
            actor="system",
            action="process",
            from_status=from_status,
            to_status=status,
            comment=None,
            at=datetime.now(UTC),
        )
    )
    row.agent_summary = agent_summary
    if notes:  # keep notes the agent recorded via record_note
        row.notes = "\n".join(filter(None, [row.notes, notes]))
    row.updated_at = datetime.now(UTC)
    s.add_all(
        m.FindingRow(
            invoice_id=invoice_id,
            code=f.code.value,
            severity=f.severity,
            line_no=f.line_no,
            expected=f.expected,
            actual=f.actual,
            message=f.message,
            source=f.source,
        )
        for f in findings
    )
    s.add_all(m.AgentStep(invoice_id=invoice_id, **st.model_dump()) for st in steps)
    s.commit()


def set_status(s: Session, invoice_id: str, status: str) -> None:
    row = s.get(m.Invoice, invoice_id)
    assert row is not None
    row.status = status
    row.updated_at = datetime.now(UTC)
    s.commit()


def clear_results(s: Session, invoice_id: str) -> None:
    """Drop findings, trace, notes, summary and draft before a reprocess. Audit rows stay."""
    s.execute(delete(m.FindingRow).where(m.FindingRow.invoice_id == invoice_id))
    s.execute(delete(m.AgentStep).where(m.AgentStep.invoice_id == invoice_id))
    row = s.get(m.Invoice, invoice_id)
    assert row is not None
    row.notes = row.agent_summary = row.email_draft = None
    s.commit()


def transition(
    s: Session,
    invoice_id: str,
    from_status: str,
    to_status: str,
    actor: str,
    action: str,
    comment: str | None,
) -> bool:
    """Compare-and-set the status and append the audit row in one transaction.

    Returns False if the invoice is no longer in `from_status` (someone else acted first).
    The audit log is append-only: nothing in this codebase updates or deletes its rows.
    """
    now = datetime.now(UTC)
    res = s.execute(
        update(m.Invoice)
        .where(m.Invoice.id == invoice_id, m.Invoice.status == from_status)
        .values(status=to_status, updated_at=now)
    )
    if res.rowcount != 1:  # type: ignore[attr-defined]
        s.rollback()
        return False
    s.add(
        m.AuditLog(
            invoice_id=invoice_id,
            actor=actor,
            action=action,
            from_status=from_status,
            to_status=to_status,
            comment=comment,
            at=now,
        )
    )
    s.commit()
    return True


def get_invoice(s: Session, invoice_id: str) -> m.Invoice | None:
    return s.get(m.Invoice, invoice_id)


def log_event(s: Session, invoice_id: str, actor: str, action: str, status: str) -> None:
    """Audit an action that does not change status (e.g. an email draft)."""
    s.add(
        m.AuditLog(
            invoice_id=invoice_id,
            actor=actor,
            action=action,
            from_status=status,
            to_status=status,
            comment=None,
            at=datetime.now(UTC),
        )
    )
    s.commit()


def add_note(s: Session, invoice_id: str, text: str) -> None:
    """Append a system note to an invoice (shown on the detail page)."""
    row = s.get(m.Invoice, invoice_id)
    assert row is not None
    row.notes = "\n".join(filter(None, [row.notes, text]))
    s.commit()
