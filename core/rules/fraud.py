"""Vendor-master fraud signals: changed bank details and GSTIN not matching the master."""

from core.models import ExceptionCode as C
from core.models import ExtractedInvoice, Finding, RuleContext
from core.rules.base import finding


def check_fraud(inv: ExtractedInvoice, ctx: RuleContext) -> list[Finding]:
    v = ctx.vendor
    if v is None:
        return []
    out: list[Finding] = []
    last4 = inv.vendor_bank_account_last4
    if last4 and v.bank_account_last4 and last4 != v.bank_account_last4:
        out.append(
            finding(
                C.BANK_DETAILS_CHANGED,
                f"Bank account ending {last4} differs from vendor master "
                f"(ending {v.bank_account_last4})",
                expected=v.bank_account_last4,
                actual=last4,
            )
        )
    if inv.vendor_gstin and v.gstin and inv.vendor_gstin != v.gstin:
        out.append(
            finding(
                C.VENDOR_MISMATCH,
                f"Invoice GSTIN {inv.vendor_gstin} differs from vendor master GSTIN {v.gstin}",
                expected=v.gstin,
                actual=inv.vendor_gstin,
            )
        )
    return out
