"""Read models for the API: list, detail and metrics. Nothing here writes."""

import json
from collections import Counter
from datetime import datetime
from typing import Any

from sqlalchemy import case, desc, func, select
from sqlalchemy.orm import Session

from core.db import models as m
from core.db.repo import load_grns, load_po
from core.pipeline import load_summary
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
        "grns": jsonable(load_grns(s, inv.po_number)) if po else [],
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
    latest: dict[str, tuple[str | None, float]] = {}
    for inv_id, action, to_status, at in audit:
        if inv_id is None or at is None:
            continue
        if action == "reprocess":
            started[inv_id] = at
        elif (t0 := started.get(inv_id) or created.get(inv_id)) is not None:
            latest[inv_id] = (to_status, (at - t0).total_seconds())
    decided = len(latest)
    stp = sum(1 for st, _ in latest.values() if st == "AUTO_APPROVED")
    llm_rows = s.execute(
        select(
            func.count(),
            func.coalesce(func.sum(m.AgentStep.input_tokens), 0),
            func.coalesce(func.sum(m.AgentStep.output_tokens), 0),
        ).where(
            m.AgentStep.input_tokens > 0
        )  # every model call writes exactly one such row
    ).one()
    return {
        "invoices": sum(by_status.values()),
        "by_status": by_status,
        "decided": decided,
        "stp_count": stp,
        "stp_rate": round(stp / decided, 4) if decided else None,
        "exceptions_by_code": exc_by_code,
        "avg_processing_seconds": (
            round(sum(t for _, t in latest.values()) / decided, 2) if decided else None
        ),
        "llm_calls": llm_rows[0],
        "llm_input_tokens": int(llm_rows[1] or 0),
        "llm_output_tokens": int(llm_rows[2] or 0),
    }
