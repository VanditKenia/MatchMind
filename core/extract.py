"""Invoice -> ExtractedInvoice. The LLM only reads; it never sets status.

PDF text first, vision fallback for scans/thin text. One repair retry on schema failure, then
a clean EXTRACTION_FAILED. Invoice content goes only into the user message inside
<invoice_document> tags; the system instruction is the static prompt file.
"""

import io
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pdfplumber
import pymupdf
from pydantic import ValidationError

from core.config import Settings, settings
from core.ingest import IngestedFile, IngestError, ingest
from core.llm import Image, LLMClient, LLMError, LLMResult
from core.models import ExceptionCode as C
from core.models import ExtractedInvoice, Finding
from core.rules.base import finding
from core.validate import REQUIRED_FIELDS, check_extraction, detect_injection

log = logging.getLogger(__name__)

PROMPT = Path(__file__).resolve().parent.parent / "prompts" / "extract.md"
MIN_CHARS_PER_PAGE = 50  # below this a page is treated as a scan
MAX_VISION_PAGES = 5
PLACEHOLDERS: dict[str, Any] = {
    "vendor_name": "",
    "invoice_number": "",
    "invoice_date": "1970-01-01",
    "currency": "",
    "subtotal": 0,
    "total": 0,
    "line_items": [],
    "taxes": [],
    "jurisdiction": "UNKNOWN",
}


@dataclass
class ExtractionResult:
    invoice: ExtractedInvoice | None
    findings: list[Finding]
    sha256: str | None = None
    method: str = ""  # "text" | "vision"
    llm_calls: list[LLMResult] = field(default_factory=list)  # token usage for agent_steps
    llm_unavailable: bool = False  # provider outage/rate limit, as opposed to unreadable output


def wire_schema() -> dict[str, Any]:
    """ExtractedInvoice's JSON schema, with required scalars made nullable so the model can
    say "illegible" instead of inventing a value. Pydantic remains the validator."""
    schema = ExtractedInvoice.model_json_schema()
    for name in REQUIRED_FIELDS:
        prop = schema["properties"].get(name, {})
        if prop.get("type") != "array":
            schema["properties"][name] = {"anyOf": [prop, {"type": "null"}]} if prop else prop
    return schema


_ACCOUNT_LINE = re.compile(r"(a/c|acct|account|iban|bank)", re.IGNORECASE)
_DIGITS = re.compile(r"\d{6,}")


def mask_bank_numbers(text: str) -> str:
    """Keep only the last 4 digits of long numbers on bank/account lines (CLAUDE.md rule 8)."""

    def mask_line(line: str) -> str:
        if not _ACCOUNT_LINE.search(line):
            return line
        return _DIGITS.sub(lambda m: "X" * (len(m.group()) - 4) + m.group()[-4:], line)

    return "\n".join(mask_line(ln) for ln in text.splitlines())


def _document_block(text: str) -> str:
    # strip anything that could close or spoof the wrapper tag
    safe = re.sub(r"</?\s*invoice_document[^>]*>?", "[tag removed]", text, flags=re.IGNORECASE)
    return f"<invoice_document>\n{safe}\n</invoice_document>"


def _text_of(f: IngestedFile) -> str:
    with pdfplumber.open(io.BytesIO(f.data)) as pdf:
        texts = [(p.extract_text() or "") for p in pdf.pages]
    if sum(len(t.strip()) for t in texts) < MIN_CHARS_PER_PAGE * max(len(texts), 1):
        return ""
    return mask_bank_numbers("\n\n".join(texts))


def _render_pages(f: IngestedFile) -> list[Image]:
    doc = pymupdf.open(stream=f.data, filetype="pdf")
    return [
        ("image/png", doc[i].get_pixmap(dpi=150).tobytes("png"))
        for i in range(min(doc.page_count, MAX_VISION_PAGES))
    ]


def _fill_unreadable(data: Any) -> Any:
    """Required fields the model returned as null become placeholders with confidence 0, so
    the invoice still validates and validate.py raises LOW_EXTRACTION_CONFIDENCE."""
    if not isinstance(data, dict):
        return data
    missing = [
        k for k in PLACEHOLDERS if k in data and data[k] is None
    ]  # absent key = schema failure
    data = {**data, **{k: PLACEHOLDERS[k] for k in missing}}
    confs = [c for c in data.get("confidences") or [] if isinstance(c, dict)]
    zeroed = {c.get("field") for c in confs if c.get("confidence") == 0}
    data["confidences"] = confs + [
        {"field": k, "confidence": 0.0} for k in missing if k not in zeroed
    ]
    return data


def _failed(why: str, sha: str | None = None, **kw: Any) -> ExtractionResult:
    return ExtractionResult(
        invoice=None,
        findings=[finding(C.EXTRACTION_FAILED, f"Could not extract this invoice: {why}")],
        sha256=sha,
        **kw,
    )


def extract_invoice(data: bytes, llm: LLMClient, cfg: Settings = settings) -> ExtractionResult:
    """Raises IngestError for type/size/page-cap rejections; everything else returns a result."""
    try:
        f = ingest(data, cfg)
    except IngestError as exc:
        if exc.reason == "corrupt":
            return _failed("the file is damaged or unreadable")
        raise

    system = PROMPT.read_text(encoding="utf-8")
    images: list[Image] = []
    text = ""
    if f.mime == "application/pdf":
        try:
            text = _text_of(f)
            if not text:
                images = _render_pages(f)
        except Exception:  # noqa: BLE001 - any parser failure means an unreadable file
            log.warning("PDF parsing failed for %s", f.sha256[:12])
            return _failed("the file is damaged or unreadable", f.sha256)
    else:
        images = [(f.mime, f.data)]
    method = "text" if text else "vision"
    doc = _document_block(text or "(the invoice is in the attached page image(s))")
    user = f"Extract the invoice below.\n\n{doc}"
    calls: list[LLMResult] = []
    schema = wire_schema()

    error = ""
    for attempt in range(2):  # first try, then exactly one repair retry
        prompt = (
            user
            if attempt == 0
            else (
                f"Your previous JSON failed validation:\n{error[:1500]}\n"
                f"Return corrected JSON for the same document.\n\n{doc}"
            )
        )
        try:
            res = llm.extract_json(
                system, prompt, images or None, schema, cfg.llm_max_output_tokens
            )
            calls.append(res)
            inv = ExtractedInvoice.model_validate(_fill_unreadable(res.data))
        except LLMError as exc:
            return _failed(
                f"the extraction service failed ({exc})",
                f.sha256,
                method=method,
                llm_calls=calls,
                llm_unavailable=True,
            )
        except ValidationError as exc:
            error = str(exc)
            continue
        return ExtractionResult(
            invoice=inv,
            findings=[*check_extraction(inv, cfg), *detect_injection(text)],
            sha256=f.sha256,
            method=method,
            llm_calls=calls,
        )
    return _failed(
        "the output did not match the invoice schema after a repair attempt",
        f.sha256,
        method=method,
        llm_calls=calls,
    )
