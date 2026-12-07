"""Supplier email draft. The LLM only words the greeting and sign-off; the list of discrepancies
is rendered here from the rules' own finding messages. Nothing in this module sends anything."""

import json
import re
from pathlib import Path

from pydantic import BaseModel, Field, ValidationError

from core.llm import LLMClient, LLMError, LLMResult
from core.models import ExceptionCode as C
from core.models import Finding

PROMPT = Path(__file__).resolve().parent.parent / "prompts" / "email.md"

# Internal signals: never shown to a supplier.
INTERNAL = {
    C.LOW_EXTRACTION_CONFIDENCE,
    C.EXTRACTION_FAILED,
    C.PROMPT_INJECTION_SUSPECTED,
}
# Rule messages that would reveal our master data (bank digits, GSTIN on file) to whoever sent
# the invoice, who may be an impostor. Replaced by a neutral, code-generated sentence.
NEUTRAL = {
    C.BANK_DETAILS_CHANGED: "The bank details on the invoice differ from those we hold on record. "
    "Please confirm them with us through your registered contact.",
    C.VENDOR_MISMATCH: "The supplier or tax registration details on the invoice do not match our "
    "records for this purchase order. Please confirm them.",
}


class EmailError(Exception):
    """Draft could not be produced (nothing to say, or the LLM failed)."""

    def __init__(self, message: str, http_status: int) -> None:
        super().__init__(message)
        self.http_status = http_status


class EmailParts(BaseModel):
    subject: str = Field(max_length=200)
    intro: str = Field(max_length=900)
    closing: str = Field(max_length=600)


def supplier_facing(findings: list[Finding]) -> list[Finding]:
    return [f for f in findings if f.severity != "INFO" and f.code not in INTERNAL]


def discrepancy_lines(findings: list[Finding]) -> list[str]:
    return [NEUTRAL.get(f.code, f.message) for f in supplier_facing(findings)]


def _clean(text: str) -> str:
    return re.sub(r"[\x00-\x08\x0b-\x1f]", " ", text).strip()


def draft_email(
    llm: LLMClient,
    vendor_name: str,
    invoice_number: str,
    po_number: str | None,
    findings: list[Finding],
) -> tuple[dict[str, str], LLMResult]:
    lines = discrepancy_lines(findings)
    if not lines:
        raise EmailError("There are no supplier-facing discrepancies to write about.", 409)
    data = {
        "supplier": vendor_name,
        "invoice_number": invoice_number,
        "po_number": po_number,
        "discrepancy_count": len(lines),
    }
    user = f"Write the email wording for this case.\n\n<invoice_data>\n{json.dumps(data)}\n</invoice_data>"
    try:
        res = llm.extract_json(
            PROMPT.read_text(encoding="utf-8"), user, None, EmailParts.model_json_schema(), 1024
        )
        parts = EmailParts.model_validate(res.data)
    except (LLMError, ValidationError) as exc:
        raise EmailError("The email draft could not be generated right now.", 503) from exc
    return compose(parts, lines, invoice_number), res


def compose(parts: EmailParts, lines: list[str], invoice_number: str) -> dict[str, str]:
    """Wording from the model (or a template) around the discrepancy list the rules wrote."""
    body = "\n\n".join(
        [
            _clean(parts.intro),
            "Points to resolve:\n" + "\n".join(f"- {ln}" for ln in lines),
            _clean(parts.closing),
        ]
    )
    subject = _clean(parts.subject).splitlines()[0] if parts.subject.strip() else ""
    return {"subject": subject or f"Invoice {invoice_number}: points to resolve", "body": body}


def draft_from_template(
    vendor_name: str, invoice_number: str, po_number: str | None, findings: list[Finding]
) -> dict[str, str]:
    """Fixed wording, used in the public demo when the model is unavailable."""
    lines = discrepancy_lines(findings)
    if not lines:
        raise EmailError("There are no supplier-facing discrepancies to write about.", 409)
    ref = f"invoice {invoice_number}" + (f" (PO {po_number})" if po_number else "")
    parts = EmailParts(
        subject=f"Invoice {invoice_number}" + (f" - {po_number}" if po_number else ""),
        intro=f"Dear {vendor_name}, we have reviewed {ref} and found points to resolve before we can proceed.",
        closing="Please send a corrected invoice, a credit note, or written confirmation if these "
        "points are not errors. Thank you. Accounts Payable",
    )
    return compose(parts, lines, invoice_number)
