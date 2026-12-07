"""Test doubles for core.llm. No network, no SDK."""

from dataclasses import dataclass
from typing import Any

import pymupdf

from core.llm import Image, LLMError, LLMResult, StepResult, ToolCall, ToolSpec, Turn


@dataclass
class Call:
    system: str
    user_text: str
    images: list[Image] | None
    schema: dict[str, Any] | None


@dataclass
class StepCall:
    system: str
    turns: list[Turn]
    tools: list[ToolSpec]


def call(tool: str, /, **args: Any) -> StepResult:
    """A scripted model turn that calls one tool."""
    return StepResult(tool_calls=[ToolCall(tool, args)], input_tokens=20, output_tokens=5)


def final(text: str) -> StepResult:
    return StepResult(text=text, input_tokens=30, output_tokens=15)


class FakeLLM:
    """Scripted LLM. `responses` feed extract_json (a dict/list, or an Exception to raise);
    `steps` feed generate_step (a StepResult, or an Exception to raise)."""

    def __init__(self, *responses: Any, steps: list[Any] | None = None) -> None:
        self.responses = list(responses)
        self.steps = list(steps or [])
        self.calls: list[Call] = []
        self.step_calls: list[StepCall] = []

    def generate_step(
        self,
        system: str,
        turns: list[Turn],
        tools: list[ToolSpec],
        max_tokens: int | None = None,
    ) -> StepResult:
        self.step_calls.append(StepCall(system, list(turns), tools))
        if not self.steps:
            raise LLMError("FakeLLM has no more scripted steps")
        r = self.steps.pop(0)
        if isinstance(r, Exception):
            raise r
        return r  # type: ignore[no-any-return]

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
