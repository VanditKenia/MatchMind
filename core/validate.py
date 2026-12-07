"""Extraction sanity checks. Pure code: decides how far to trust what the LLM read.

Arithmetic problems on lines/subtotal usually mean a misread, so they lower confidence and
surface as LOW_EXTRACTION_CONFIDENCE. subtotal + tax vs total is left to the TOTAL_MISMATCH
rule in rules/match.py, since a wrong printed total is a real invoice error, not a misread.
"""

from decimal import Decimal

from core.config import Settings, settings
from core.models import ExceptionCode as C
from core.models import ExtractedInvoice, Finding
from core.rules.base import finding

# Fields that must be read with confidence >= EXTRACTION_MIN_CONFIDENCE (US1).
REQUIRED_FIELDS = (
    "vendor_name",
    "invoice_number",
    "invoice_date",
    "currency",
    "subtotal",
    "total",
    "line_items",
)


def arithmetic_issues(inv: ExtractedInvoice, cfg: Settings = settings) -> dict[str, list[str]]:
    """Map of field -> problems. Keys: 'line_items', 'subtotal', 'total'."""
    tol = cfg.total_tolerance_abs
    issues: dict[str, list[str]] = {}
    # shortcut: assumes no line discounts, so amount == qty x price; relax if real invoices need it
    for ln in inv.line_items:
        if abs(ln.quantity * ln.unit_price - ln.amount) > tol:
            issues.setdefault("line_items", []).append(
                f"line {ln.line_no}: {ln.quantity} x {ln.unit_price} != {ln.amount}"
            )
    lines_sum = sum((ln.amount for ln in inv.line_items), Decimal(0))
    if abs(lines_sum - inv.subtotal) > tol:
        issues.setdefault("subtotal", []).append(
            f"lines sum {lines_sum} != subtotal {inv.subtotal}"
        )
    tax = sum((t.amount for t in inv.taxes), Decimal(0))
    if abs(inv.subtotal + tax - inv.total) > tol:
        issues.setdefault("total", []).append(
            f"subtotal + tax {inv.subtotal + tax} != total {inv.total}"
        )
    return issues


def check_extraction(inv: ExtractedInvoice, cfg: Settings = settings) -> list[Finding]:
    conf = {c.field: c.confidence for c in inv.confidences}
    issues = arithmetic_issues(inv, cfg)
    out: list[Finding] = []
    for name in REQUIRED_FIELDS:
        c = conf.get(name, 0.0)  # a field the model did not vouch for is not trusted
        reasons = (
            [f"confidence {c:.2f} below {cfg.extraction_min_confidence}"]
            if (c < cfg.extraction_min_confidence)
            else []
        )
        if name in ("line_items", "subtotal"):  # 'total' is the match rule's job, see module doc
            reasons += issues.get(name, [])
        if reasons:
            out.append(
                finding(
                    C.LOW_EXTRACTION_CONFIDENCE,
                    f"Field '{name}' may be misread: {'; '.join(reasons)}",
                    expected=f">= {cfg.extraction_min_confidence}",
                    actual=f"{c:.2f}",
                )
            )
    return out
