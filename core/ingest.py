"""Upload gatekeeping: type by magic bytes, size and page caps, SHA-256. No LLM."""

import hashlib
from dataclasses import dataclass
from typing import Literal

import pymupdf

from core.config import Settings, settings

MAGIC = {
    b"%PDF-": "application/pdf",
    b"\x89PNG\r\n\x1a\n": "image/png",
    b"\xff\xd8\xff": "image/jpeg",
}


class IngestError(Exception):
    def __init__(self, reason: Literal["type", "size", "pages", "corrupt"], message: str) -> None:
        super().__init__(message)
        self.reason = reason


@dataclass(frozen=True)
class IngestedFile:
    data: bytes
    mime: str
    sha256: str
    pages: int


def ingest(data: bytes, cfg: Settings = settings) -> IngestedFile:
    mime = next((m for magic, m in MAGIC.items() if data.startswith(magic)), None)
    if mime is None:  # extension and client-supplied content type are never trusted
        raise IngestError("type", "Unsupported file type. Use PDF, PNG or JPG.")
    if len(data) > cfg.max_upload_mb * 1024 * 1024:
        raise IngestError("size", f"File exceeds {cfg.max_upload_mb} MB.")
    pages = 1
    if mime == "application/pdf":
        try:
            pages = pymupdf.open(stream=data, filetype="pdf").page_count
        except Exception as exc:
            raise IngestError("corrupt", "PDF could not be opened.") from exc
        if pages < 1:
            raise IngestError("corrupt", "PDF has no readable pages.")
        if pages > cfg.max_pdf_pages:
            raise IngestError("pages", f"PDF has {pages} pages; the limit is {cfg.max_pdf_pages}.")
    # shortcut: no wall-clock timeout around PyMuPDF; add one when parsing runs in a worker pool
    return IngestedFile(data=data, mime=mime, sha256=hashlib.sha256(data).hexdigest(), pages=pages)
