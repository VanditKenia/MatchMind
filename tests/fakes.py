"""Test doubles for core.llm. No network, no SDK."""

from dataclasses import dataclass
from typing import Any

import pymupdf

from core.llm import Image, LLMError, LLMResult


@dataclass
class Call:
    system: str
    user_text: str
    images: list[Image] | None
    schema: dict[str, Any] | None


class FakeLLM:
    """Returns queued responses in order: a dict/list (JSON), or an Exception to raise."""

    def __init__(self, *responses: Any) -> None:
        self.responses = list(responses)
        self.calls: list[Call] = []

    def extract_json(
        self,
        system: str,
        user_text: str,
        images: list[Image] | None = None,
        json_schema: dict[str, Any] | None = None,
        max_tokens: int | None = None,
    ) -> LLMResult:
        self.calls.append(Call(system, user_text, images, json_schema))
        if not self.responses:
            raise LLMError("FakeLLM has no more responses")
        r = self.responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return LLMResult(data=r, raw_text="", input_tokens=10, output_tokens=5)


def text_pdf(*lines: str, pages: int = 1) -> bytes:
    doc = pymupdf.open()
    for _ in range(pages):
        page = doc.new_page()
        for i, ln in enumerate(lines):
            page.insert_text((50, 60 + 16 * i), ln)
    return bytes(doc.tobytes())


def blank_pdf(pages: int = 1) -> bytes:
    """A 'scan': pages with no extractable text."""
    doc = pymupdf.open()
    for _ in range(pages):
        doc.new_page()
    return bytes(doc.tobytes())


def png_bytes() -> bytes:
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 20, 20), False)
    pix.clear_with(255)
    return bytes(pix.tobytes("png"))
