"""Pure formatting helpers (no Streamlit, no API). UI_UX.md §3 and §6."""

import re
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation

# status -> (icon, label, badge colour). The label is always shown: colour is never the only cue.
STATUS: dict[str, tuple[str, str, str]] = {
    "AUTO_APPROVED": ("✓", "Auto-approved", "green"),
    "EXCEPTION": ("!", "Needs review", "orange"),
    "BLOCKED": ("⛔", "Blocked", "red"),
    "ON_HOLD": ("⏸", "On hold", "blue"),
    "APPROVED": ("—", "Approved", "gray"),
    "REJECTED": ("—", "Rejected", "gray"),
    "RECEIVED": ("…", "Reading document", "gray"),
    "EXTRACTED": ("…", "Matching", "gray"),
}
SEVERITY: dict[str, tuple[str, str]] = {
    "BLOCK": ("BLOCK", "red"),
    "WARN": ("WARN", "orange"),
    "INFO": ("INFO", "gray"),
}
CODE_TITLES = {
    "PRICE_VARIANCE": "Price variance",
    "QTY_EXCEEDS_RECEIPT": "Invoiced more than received",
    "QTY_EXCEEDS_PO": "Invoiced more than ordered",
    "PO_NOT_FOUND": "PO not found",
    "PO_CLOSED": "PO is closed",
    "VENDOR_MISMATCH": "Vendor mismatch",
    "CURRENCY_MISMATCH": "Currency mismatch",
    "TOTAL_MISMATCH": "Total does not add up",
    "DUPLICATE_INVOICE": "Duplicate invoice",
    "POSSIBLE_DUPLICATE": "Possible duplicate",
    "BANK_DETAILS_CHANGED": "Bank details changed",
    "GSTIN_INVALID": "Invalid GSTIN",
    "TAX_TYPE_MISMATCH": "Wrong tax type",
    "TAX_AMOUNT_MISMATCH": "Tax amount mismatch",
    "HSN_INVALID": "HSN/SAC format",
    "LOW_EXTRACTION_CONFIDENCE": "Hard-to-read field",
    "EXTRACTION_FAILED": "Could not read invoice",
    "PROMPT_INJECTION_SUSPECTED": "Instruction-like text in document",
}
# Plain-language help for jargon (UI_UX §6: no jargon without a tooltip).
GLOSSARY = {
    "PO": "Purchase Order: what we agreed to buy, with quantity and price.",
    "GRN": "Goods Receipt Note: what the warehouse actually received.",
    "GSTIN": "15-character GST registration number; the first 2 digits are the state code.",
    "HSN": "HSN/SAC: goods and services classification code on a GST invoice.",
    "STP": "Straight-through processing: invoices cleared with no human touch.",
    "ITC": "Input Tax Credit: lost if the supplier's GST invoice is wrong.",
}
_MD_SPECIAL = re.compile(r"([\\`*_{}\[\]()<>#+!|~$&:])")


def safe(text: object) -> str:
    """Escape markdown/HTML so model-derived text cannot format or link (SECURITY T3)."""
    return _MD_SPECIAL.sub(r"\\\1", "" if text is None else str(text))


def code_title(code: str | None) -> str:
    return CODE_TITLES.get(code or "", (code or "").replace("_", " ").capitalize())


def status_text(status: str) -> str:
    icon, label, _ = STATUS.get(status, ("", status.replace("_", " ").title(), "gray"))
    return f"{icon} {label}".strip()


def status_markdown(status: str) -> str:
    icon, label, color = STATUS.get(status, ("", status.replace("_", " ").title(), "gray"))
    return f":{color}-badge[{icon} {label}]"


def severity_markdown(severity: str) -> str:
    label, color = SEVERITY.get(severity, (severity, "gray"))
    return f":{color}-badge[{label}]"


def progress_text(status: str, finding_count: int = 0) -> str:
    """Upload progress row: 'Extracting…' -> 'Matching…' -> '⚠ Exception (2 findings)'."""
    plural = "" if finding_count == 1 else "s"
    return {
        "RECEIVED": "Extracting…",
        "EXTRACTED": "Matching…",
        "AUTO_APPROVED": "✓ Auto-approved",
        "EXCEPTION": f"⚠ Exception ({finding_count} finding{plural})",
        "BLOCKED": f"⛔ Blocked ({finding_count} finding{plural})",
    }.get(status, status_text(status))


FINAL = {"AUTO_APPROVED", "EXCEPTION", "BLOCKED", "ON_HOLD", "APPROVED", "REJECTED"}


def _group_indian(digits: str) -> str:
    """4,12,300: the last three digits, then groups of two."""
    if len(digits) <= 3:
        return digits
    head, tail = digits[:-3], digits[-3:]
    return re.sub(r"(\d)(?=(\d\d)+$)", r"\1,", head) + "," + tail


def _dec(value: object) -> Decimal | None:
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None


def number(value: object, places: int | None = None) -> str:
    """Indian digit grouping. places=None keeps decimals only when they are not zero."""
    d = _dec(value)
    if d is None:
        return "—"
    neg = d < 0
    d = abs(d)
    if places is None:
        places = 0 if d == d.to_integral_value() else 2
    q = f"{d:.{places}f}"
    whole, _, frac = q.partition(".")
    out = _group_indian(whole) + (f".{frac}" if frac else "")
    return f"-{out}" if neg else out


def quantity(value: object) -> str:
    d = _dec(value)
    if d is None:
        return "—"
    return format(d.normalize(), "f")


def money(value: object, currency: str | None = "INR") -> str:
    """₹4,12,300 for INR (paise shown only when present); ISO code + Western grouping otherwise."""
    d = _dec(value)
    if d is None:
        return "—"
    if (currency or "INR") == "INR":
        return f"₹{number(d)}"
    return f"{currency} {d:,.2f}"


def age(iso: str | None, now: datetime | None = None) -> str:
    if not iso:
        return "—"
    try:
        t = datetime.fromisoformat(iso)
    except ValueError:
        return "—"
    if t.tzinfo is None:  # the API stores UTC without an offset
        t = t.replace(tzinfo=UTC)
    secs = max(0, int(((now or datetime.now(UTC)) - t).total_seconds()))
    if secs < 90:
        return "just now"
    if secs < 3600 * 2:
        return f"{secs // 60} min"
    if secs < 86400 * 2:
        return f"{secs // 3600} h"
    return f"{secs // 86400} d"
