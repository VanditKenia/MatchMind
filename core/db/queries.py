"""Read models for the API: list, detail and metrics. Nothing here writes."""

import json
from collections import Counter
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import case, desc, func, select
from sqlalchemy.orm import Session

from core.db import models as m
from core.db.repo import load_grns, load_po
from core.models import ExtractedInvoice, GrnData, PoData
from core.pipeline import load_summary
from core.rules.match import find_po_line
from core.tools.context import jsonable
from core.tools.po import po_total

STATUS_RANK = {
    "BLOCKED": 0,
    "EXCEPTION": 1,
    "RECEIVED": 2,
    "EXTRACTED": 2,
    "ON_HOLD": 3,
    "AUTO_APPROVED": 4,
    "APPROVED": 5,
    "REJECTED": 6,
}
SEVERITY_RANK = {"BLOCK": 0, "WARN": 1, "INFO": 2}
SORTS = ("severity", "amount", "age", "vendor")


def _iso(d: datetime | None) -> str | None:
    return d.isoformat() if d else None


def list_invoices(
    s: Session,
    statuses: list[str] | None = None,
    vendor: str | None = None,
    sort: str = "severity",
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    rank = case(STATUS_RANK, value=m.Invoice.status, else_=9)
    orders: dict[str, list[Any]] = {
        "severity": [rank, desc(m.Invoice.total), m.Invoice.created_at],  # then amount, then oldest
        "amount": [desc(m.Invoice.total)],
        "age": [m.Invoice.created_at],  # oldest first
        "vendor": [m.Vendor.name, desc(m.Invoice.created_at)],
    }
    order = orders[sort]
    q = select(m.Invoice, m.Vendor.name).join(
        m.Vendor, m.Vendor.id == m.Invoice.vendor_id, isouter=True
    )
    if statuses:
        q = q.where(m.Invoice.status.in_(statuses))
    if vendor:
        q = q.where(m.Vendor.name.icontains(vendor, autoescape=True) | (m.Vendor.id == vendor))
    total = s.scalar(select(func.count()).select_from(q.subquery())) or 0
    rows = s.execute(q.order_by(*order).limit(limit).offset(offset)).all()

    top: dict[str, tuple[int, str]] = {}
    counts: Counter[str] = Counter()
    ids = [inv.id for inv, _ in rows]
    for f in s.scalars(select(m.FindingRow).where(m.FindingRow.invoice_id.in_(ids))):
        assert f.invoice_id is not None and f.code is not None
        counts[f.invoice_id] += 1
        r = (SEVERITY_RANK.get(f.severity or "INFO", 3), f.code)
        if f.invoice_id not in top or r < top[f.invoice_id]:
            top[f.invoice_id] = r
    items = [
        {
            "id": inv.id,
            "status": inv.status,
            "vendor": vname,
            "invoice_number": inv.invoice_number,
            "po_number": inv.po_number,
            "total": str(inv.total) if inv.total is not None else None,
            "currency": inv.currency,
            "top_finding": top[inv.id][1] if inv.id in top else None,
            "finding_count": counts[inv.id],
            "created_at": _iso(inv.created_at),
        }
        for inv, vname in rows
    ]
    return {"total": total, "limit": limit, "offset": offset, "items": items}


FLAG_OF_CODE = {
    "PRICE_VARIANCE": "price",
    "QTY_EXCEEDS_RECEIPT": "qty_receipt",
    "QTY_EXCEEDS_PO": "qty_po",
}


def build_comparison(
    inv: ExtractedInvoice, po: PoData | None, grns: list[GrnData], findings: list[m.FindingRow]
) -> list[dict[str, Any]]:
    """Invoice vs PO vs GRN per invoice line. Rows are paired with the rules' own matcher and
    the mismatch flags are the rules' findings, so the UI never recomputes a verdict."""
    flags: dict[int, set[str]] = {}
    for f in findings:
        if f.code in FLAG_OF_CODE and f.line_no is not None:
            flags.setdefault(f.line_no, set()).add(FLAG_OF_CODE[f.code])
    rows = []
    for ln in inv.line_items:
        pl = find_po_line(ln, po) if po else None
        received = (
            sum((g.received.get(pl.line_no, Decimal(0)) for g in grns), Decimal(0)) if pl else None
        )
        rows.append(
            {
                "line_no": ln.line_no,
                "description": ln.description,
                "inv_qty": str(ln.quantity),
                "po_qty": str(pl.quantity) if pl else None,
                "grn_qty": str(received) if received is not None else None,
                "inv_price": str(ln.unit_price),
                "po_price": str(pl.unit_price) if pl else None,
                "flags": sorted(flags.get(ln.line_no, set())),
            }
        )
    return rows


def invoice_detail(s: Session, invoice_id: str) -> dict[str, Any] | None:
    inv = s.get(m.Invoice, invoice_id)
    if inv is None:
        return None
    vendor = s.get(m.Vendor, inv.vendor_id) if inv.vendor_id else None
    po = load_po(s, inv.po_number)
    findings = s.scalars(
        select(m.FindingRow).where(m.FindingRow.invoice_id == invoice_id).order_by(m.FindingRow.id)
    ).all()
    steps = s.scalars(
        select(m.AgentStep).where(m.AgentStep.invoice_id == invoice_id).order_by(m.AgentStep.id)
    ).all()
    audit = s.scalars(
        select(m.AuditLog).where(m.AuditLog.invoice_id == invoice_id).order_by(m.AuditLog.id)
    ).all()
    summary = load_summary(inv.agent_summary)
    grns = load_grns(s, inv.po_number) if po else []
    return {
        "id": inv.id,
        "status": inv.status,
        "created_at": _iso(inv.created_at),
        "updated_at": _iso(inv.updated_at),
        "extracted": json.loads(inv.extracted_json) if inv.extracted_json else None,
        "vendor": (
            jsonable(
                {
                    "id": vendor.id,
                    "name": vendor.name,
                    "email": vendor.email,
                    "bank_account_last4": vendor.bank_account_last4,
                }
            )
            if vendor
            else None
        ),
        "findings": [
            {
                "code": f.code,
                "severity": f.severity,
                "line_no": f.line_no,
                "expected": f.expected,
                "actual": f.actual,
                "message": f.message,
                "source": f.source,
            }
            for f in findings
        ],
        "po": {**jsonable(po), "total": str(po_total(po))} if po else None,
        "comparison": (
            build_comparison(
                ExtractedInvoice.model_validate_json(inv.extracted_json), po, grns, list(findings)
            )
            if inv.extracted_json
            else []
        ),
        "grns": jsonable(grns),
        "agent_summary": summary.model_dump(),
        "agent_steps": [
            {
                "step": a.step,
                "tool_name": a.tool_name,
                "tool_input": a.tool_input,
                "tool_output": a.tool_output,
                "reasoning": a.reasoning,
                "latency_ms": a.latency_ms,
                "input_tokens": a.input_tokens,
                "output_tokens": a.output_tokens,
            }
            for a in steps
        ],
        "notes": inv.notes,
        "email_draft": json.loads(inv.email_draft) if inv.email_draft else None,
        "audit": [
            {
                "actor": a.actor,
                "action": a.action,
                "from_status": a.from_status,
                "to_status": a.to_status,
                "comment": a.comment,
                "at": _iso(a.at),
            }
            for a in audit
        ],
    }


def metrics(s: Session) -> dict[str, Any]:
    by_status = {
        r[0]: r[1]
        for r in s.execute(select(m.Invoice.status, func.count()).group_by(m.Invoice.status))
    }
    n_inv = func.count(func.distinct(m.FindingRow.invoice_id))
    exc_by_code = {
        r[0]: r[1]
        for r in s.execute(
            select(m.FindingRow.code, n_inv).group_by(m.FindingRow.code).order_by(desc(n_inv))
        )
    }
    # Latest system decision per invoice (reprocessing replaces the earlier one).
    # shortcut: computed in Python from audit rows; push into SQL when volumes grow.
    audit = s.execute(
        select(m.AuditLog.invoice_id, m.AuditLog.action, m.AuditLog.to_status, m.AuditLog.at)
        .where(m.AuditLog.action.in_(["process", "reprocess"]))
        .order_by(m.AuditLog.id)
    ).all()
    created = {r[0]: r[1] for r in s.execute(select(m.Invoice.id, m.Invoice.created_at))}
    started: dict[str, datetime] = {}
    latest: dict[str, tuple[str | None, float, datetime]] = {}
    for inv_id, action, to_status, at in audit:
        if inv_id is None or at is None:
            continue
        if action == "reprocess":
            started[inv_id] = at
        elif (t0 := started.get(inv_id) or created.get(inv_id)) is not None:
            latest[inv_id] = (to_status, (at - t0).total_seconds(), at)
    decided = len(latest)
    stp = sum(1 for st, _, _ in latest.values() if st == "AUTO_APPROVED")
    llm_rows = s.execute(
        select(
            func.count(),
            func.coalesce(func.sum(m.AgentStep.input_tokens), 0),
            func.coalesce(func.sum(m.AgentStep.output_tokens), 0),
        ).where(
            m.AgentStep.input_tokens > 0
        )  # every model call writes exactly one such row
    ).one()
    by_day: dict[str, list[int]] = {}
    for st, _, at in latest.values():
        d = by_day.setdefault(at.date().isoformat(), [0, 0])
        d[0] += 1
        d[1] += st == "AUTO_APPROVED"
    risk, other_ccy = _value_at_risk(s)
    return {
        "invoices": sum(by_status.values()),
        "by_status": by_status,
        "decided": decided,
        "stp_count": stp,
        "stp_rate": round(stp / decided, 4) if decided else None,
        "exceptions_by_code": exc_by_code,
        "value_at_risk_inr": str(risk["INR"]),
        "value_at_risk_other_currency_invoices": other_ccy,
        "stp_by_day": [
            {"date": d, "decided": v[0], "stp": v[1]} for d, v in sorted(by_day.items())
        ],
        "top_vendors": _top_vendors(s),
        "avg_processing_seconds": (
            round(sum(t for _, t, _ in latest.values()) / decided, 2) if decided else None
        ),
        "llm_calls": llm_rows[0],
        "llm_input_tokens": int(llm_rows[1] or 0),
        "llm_output_tokens": int(llm_rows[2] or 0),
    }


OPEN_AT_RISK = ("BLOCKED", "EXCEPTION")


def _value_at_risk(s: Session) -> tuple[dict[str, Decimal], int]:
    """Sum of invoice totals still needing a decision. Only INR is summed; the rest is counted."""
    total = {"INR": Decimal(0)}
    other = 0
    for amount, ccy in s.execute(
        select(m.Invoice.total, m.Invoice.currency).where(m.Invoice.status.in_(OPEN_AT_RISK))
    ):
        if ccy == "INR" and amount is not None:
            total["INR"] += amount
        else:
            other += 1
    return total, other


def _top_vendors(s: Session, limit: int = 10) -> list[dict[str, Any]]:
    """Vendors by number of invoices ever flagged WARN/BLOCK, with INR value still at risk."""
    flagged = select(m.FindingRow.invoice_id).where(m.FindingRow.severity.in_(["WARN", "BLOCK"]))
    stats: dict[str, dict[str, Any]] = {}
    rows = s.execute(
        select(m.Invoice.id, m.Invoice.status, m.Invoice.total, m.Invoice.currency, m.Vendor.name)
        .join(m.Vendor, m.Vendor.id == m.Invoice.vendor_id, isouter=True)
        .where(m.Invoice.id.in_(flagged))
    )
    for _, status, total, ccy, vendor in rows:
        v = stats.setdefault(
            vendor or "(unknown vendor)",
            {
                "vendor": vendor or "(unknown vendor)",
                "flagged_invoices": 0,
                "value_at_risk": Decimal(0),
            },
        )
        v["flagged_invoices"] += 1
        if status in OPEN_AT_RISK and ccy == "INR" and total is not None:
            v["value_at_risk"] += total
    out = sorted(stats.values(), key=lambda v: (-v["flagged_invoices"], v["vendor"]))[:limit]
    return [{**v, "value_at_risk": str(v["value_at_risk"])} for v in out]
