"""Exact and near-duplicate detection against previously seen invoices."""

import re

from core.config import Settings, settings
from core.models import ExceptionCode as C
from core.models import ExtractedInvoice, Finding, PriorInvoice, RuleContext
from core.rules.base import finding


def _norm(number: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", number.upper())


def check_duplicates(
    inv: ExtractedInvoice, ctx: RuleContext, cfg: Settings = settings
) -> list[Finding]:
    priors = [p for p in ctx.priors if p.status != "REJECTED"]
    same_vendor = [p for p in priors if ctx.vendor is not None and p.vendor_id == ctx.vendor.id]
    for p in priors:
        if ctx.file_sha256 and p.file_sha256 == ctx.file_sha256:
            return [_exact(p, "same file")]
    for p in same_vendor:
        if _norm(p.invoice_number) == _norm(inv.invoice_number):
            return [_exact(p, "same vendor and invoice number")]
    for p in same_vendor:
        days = abs((p.invoice_date - inv.invoice_date).days)
        if p.total == inv.total and days <= cfg.duplicate_window_days:
            return [_near(inv, p, cfg)]
    return []


def _exact(p: PriorInvoice, why: str) -> Finding:
    return finding(
        C.DUPLICATE_INVOICE,
        f"Duplicate of invoice {p.invoice_number} ({p.id}): {why}",
        expected="no earlier invoice",
        actual=p.id,
    )


def _near(inv: ExtractedInvoice, p: PriorInvoice, cfg: Settings) -> Finding:
    return finding(
        C.POSSIBLE_DUPLICATE,
        f"Same vendor and total {inv.total} as {p.invoice_number} ({p.id}) "
        f"within {cfg.duplicate_window_days} days",
        expected="no similar invoice",
        actual=p.id,
    )
