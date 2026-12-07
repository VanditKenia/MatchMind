"""Indian GST checks. Pure functions; skipped entirely for non-Indian invoices."""

import logging
import re
from decimal import Decimal

from core.config import Settings, settings
from core.models import ExceptionCode as C
from core.models import ExtractedInvoice, Finding
from core.rules.base import finding

log = logging.getLogger(__name__)

CHARS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
GSTIN_RE = re.compile(r"^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")
HSN_RE = re.compile(r"^(\d{4}|\d{6}|\d{8})$")


def gstin_checksum(first14: str) -> str:
    total = 0
    for i, ch in enumerate(first14):
        prod = CHARS.index(ch) * (1 if i % 2 == 0 else 2)
        total += prod // 36 + prod % 36
    return CHARS[(36 - total % 36) % 36]


def gstin_is_valid(gstin: str) -> bool:
    return bool(GSTIN_RE.match(gstin)) and gstin_checksum(gstin[:14]) == gstin[14]


def check_gst(inv: ExtractedInvoice, cfg: Settings = settings) -> list[Finding]:
    if inv.jurisdiction != "IN":
        log.info("GST not applicable (jurisdiction: %s)", inv.jurisdiction)
        return []
    return [
        *_gstin_check(inv),
        *_tax_type_check(inv, cfg),
        *_tax_amount_check(inv, cfg),
        *_hsn_check(inv),
    ]


def _gstin_check(inv: ExtractedInvoice) -> list[Finding]:
    g = inv.vendor_gstin
    if g is None or not gstin_is_valid(g):
        return [
            finding(
                C.GSTIN_INVALID,
                f"Supplier GSTIN {g or '(missing)'} fails format/checksum validation",
                expected="valid 15-char GSTIN",
                actual=g,
            )
        ]
    return []


def _tax_type_check(inv: ExtractedInvoice, cfg: Settings) -> list[Finding]:
    g = inv.vendor_gstin
    if g is None or not g[:2].isdigit() or not inv.taxes:
        return []
    buyer_state = inv.place_of_supply_state_code or cfg.buyer_state_code
    intra = g[:2] == buyer_state
    types = {t.type for t in inv.taxes}
    expected = {"CGST", "SGST"} if intra else {"IGST"}
    if types & {"CGST", "SGST", "IGST"} != expected:
        return [
            finding(
                C.TAX_TYPE_MISMATCH,
                f"{'Intra' if intra else 'Inter'}-state supply ({g[:2]} -> {buyer_state}) "
                f"should charge {'+'.join(sorted(expected))}",
                expected="+".join(sorted(expected)),
                actual="+".join(sorted(types)),
            )
        ]
    return []


def _tax_amount_check(inv: ExtractedInvoice, cfg: Settings) -> list[Finding]:
    tol = cfg.total_tolerance_abs
    out: list[Finding] = []
    by_type = {t.type: t.amount for t in inv.taxes}
    if "CGST" in by_type and "SGST" in by_type and abs(by_type["CGST"] - by_type["SGST"]) > tol:
        out.append(
            finding(
                C.TAX_AMOUNT_MISMATCH,
                f"CGST {by_type['CGST']} differs from SGST {by_type['SGST']}",
                expected=str(by_type["CGST"]),
                actual=str(by_type["SGST"]),
            )
        )
    for t in inv.taxes:
        if t.type not in {"CGST", "SGST", "IGST"} or t.rate_pct is None:
            continue
        # base = lines taxed at this slab (a CGST/SGST rate is half the line rate)
        slab = t.rate_pct if t.type == "IGST" else t.rate_pct * 2
        base = (
            sum((ln.amount for ln in inv.line_items if ln.tax_rate_pct == slab), Decimal(0))
            or inv.subtotal
        )
        expected = base * t.rate_pct / 100
        if abs(expected - t.amount) > tol:
            out.append(
                finding(
                    C.TAX_AMOUNT_MISMATCH,
                    f"{t.type} {t.amount} vs {t.rate_pct}% of {base} = {expected:.2f}",
                    expected=f"{expected:.2f}",
                    actual=str(t.amount),
                )
            )
    return out


def _hsn_check(inv: ExtractedInvoice) -> list[Finding]:
    return [
        finding(
            C.HSN_INVALID,
            f"HSN/SAC '{ln.hsn_sac or ''}' is not 4, 6 or 8 digits",
            ln.line_no,
            "4/6/8 digits",
            ln.hsn_sac,
        )
        for ln in inv.line_items
        if ln.hsn_sac is None or not HSN_RE.match(ln.hsn_sac)
    ]
