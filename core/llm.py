"""The only module that talks to an LLM provider (currently Google Gemini via google-genai).

Everything else depends on the `LLMClient` protocol, so the provider can be swapped and tests
can inject a fake. The API key is never logged.
"""

import json
import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

from core.config import settings

log = logging.getLogger(__name__)

Image = tuple[str, bytes]  # (mime type, raw bytes)


class LLMError(Exception):
    """Provider call failed after retries, or returned unusable output."""


@dataclass(frozen=True)
class LLMResult:
    data: Any  # parsed JSON
    raw_text: str
    input_tokens: int = 0
    output_tokens: int = 0
    latency_ms: int = 0


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, Any]  # JSON schema for the arguments object


@dataclass(frozen=True)
class ToolCall:
    name: str
    args: dict[str, Any]


@dataclass(frozen=True)
class ToolResult:
    name: str
    output: Any  # JSON-serialisable


@dataclass
class Turn:
    """One conversation turn, provider-neutral. `raw` is the provider's own copy of a model
    turn (Gemini 3 needs its thought signatures replayed after a function call)."""

    role: Literal["user", "model", "tool"]
    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    tool_results: list[ToolResult] = field(default_factory=list)
    raw: Any = None


@dataclass(frozen=True)
class StepResult:
    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    raw: Any = None
    input_tokens: int = 0
    output_tokens: int = 0
    latency_ms: int = 0


class LLMClient(Protocol):
    def generate_step(
        self,
        system: str,
        turns: list[Turn],
        tools: list[ToolSpec],
        max_tokens: int | None = None,
    ) -> StepResult:
        """One temperature-0 model turn with tools available: returns tool calls or final text.

        `system` is fixed instructions only; untrusted content belongs in `turns`.
        """
        ...

    def extract_json(
        self,
        system: str,
        user_text: str,
        images: list[Image] | None = None,
        json_schema: dict[str, Any] | None = None,
        max_tokens: int | None = None,
    ) -> LLMResult:
        """One temperature-0 call returning parsed JSON.

        `system` is fixed instructions only. Untrusted document text belongs in `user_text`.
        """
        ...


# JSON-schema keywords Gemini's structured output accepts; the rest are stripped.
_ALLOWED = {
    "type",
    "format",
    "description",
    "enum",
    "items",
    "properties",
    "required",
    "nullable",
    "anyOf",
    "minItems",
    "maxItems",
    "minimum",
    "maximum",
    "propertyOrdering",
}


def to_gemini_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """Inline $refs and drop keywords Gemini rejects (Pydantic v2 schemas use both).

    Pydantic still validates the response; this schema only steers generation.
    """
    defs = schema.get("$defs", {})

    def walk(node: Any) -> Any:
        if isinstance(node, list):
            return [walk(n) for n in node]
        if not isinstance(node, dict):
            return node
        if "$ref" in node:
            return walk(defs[node["$ref"].rsplit("/", 1)[-1]])
        out: dict[str, Any] = {}
        for k, v in node.items():
            if k == "properties":
                out[k] = {name: walk(sub) for name, sub in v.items()}
            elif k in _ALLOWED:
                out[k] = walk(v)
        if "anyOf" in out:
            members = out["anyOf"]
            if any(m.get("type") == "number" for m in members):  # Pydantic Decimal: number|string
                members = [m for m in members if m.get("type") != "string"]
            non_null = [m for m in members if m.get("type") != "null"]
            if len(non_null) == 1:  # Optional[X] -> nullable X
                nullable = len(non_null) < len(members)
                rest = {k: v for k, v in out.items() if k != "anyOf"}
                out = {**rest, **non_null[0], **({"nullable": True} if nullable else {})}
            else:
                out["anyOf"] = members
        return out

    return walk({k: v for k, v in schema.items() if k != "$defs"})  # type: ignore[no-any-return]


def _retry_delay(exc: Exception, attempt: int) -> float:
    """Server-suggested delay if present ("retry in 12.3s"), else exponential backoff."""
    m = re.search(r"retry(?:Delay)?\D{0,12}(\d+(?:\.\d+)?)\s*s", str(exc), re.IGNORECASE)
    return min(float(m.group(1)) + 1, 60.0) if m else float(2 ** (attempt + 1))


def _daily_quota_exhausted(exc: Exception) -> bool:
    """A 429 for the per-day free-tier limit resets in hours; retrying it only wastes minutes."""
    text = str(exc).lower()
    return "per day" in text or "perday" in text


def _retryable(exc: Exception) -> bool:
    code = getattr(exc, "code", None) or getattr(exc, "status_code", None)
    if isinstance(code, int):
        if code == 429 and _daily_quota_exhausted(exc):
            return False
        return code == 429 or code >= 500
    return isinstance(exc, (TimeoutError, ConnectionError))


def _describe(exc: Exception) -> str:
    """Status + short reason for logs and errors; the API key is never included."""
    msg = str(exc)
    if settings.gemini_api_key:
        msg = msg.replace(settings.gemini_api_key, "<redacted>")
    return f"{type(exc).__name__} {getattr(exc, 'code', '')} {msg[:200]}".strip()


class GeminiClient:
    def __init__(
        self,
        api_key: str | None = None,
        model: str | None = None,
        client: Any = None,
        sleep: Callable[[float], None] = time.sleep,
        max_retries: int = 3,
    ) -> None:
        self.model = model or settings.llm_model
        self._sleep = sleep
        self._max_retries = max_retries
        if client is None:
            key = api_key or settings.gemini_api_key
            if not key:
                raise LLMError("GEMINI_API_KEY is not set (put it in .env)")
            from google import genai
            from google.genai import types

            client = genai.Client(
                api_key=key, http_options=types.HttpOptions(timeout=settings.llm_timeout_ms)
            )
        self._client = client

    def _generate(self, contents: list[Any], config: Any) -> tuple[Any, int]:
        """generate_content with retry/backoff on 429/5xx. Returns (response, latency_ms)."""
        for attempt in range(self._max_retries + 1):
            t0 = time.monotonic()
            try:
                resp = self._client.models.generate_content(
                    model=self.model, contents=contents, config=config
                )
                return resp, int((time.monotonic() - t0) * 1000)
            except Exception as exc:  # SDK raises its own error types
                if not _retryable(exc) or attempt == self._max_retries:
                    raise LLMError(f"LLM call failed: {_describe(exc)}") from exc
                delay = _retry_delay(exc, attempt)
                log.warning(
                    "LLM call failed (%s); retry %d in %.0fs",
                    type(exc).__name__,
                    attempt + 1,
                    delay,
                )
                self._sleep(delay)
        raise LLMError("unreachable")  # pragma: no cover

    def generate_step(
        self,
        system: str,
        turns: list[Turn],
        tools: list[ToolSpec],
        max_tokens: int | None = None,
    ) -> StepResult:
        from google.genai import types

        contents: list[Any] = []
        for t in turns:
            if t.role == "user":
                contents.append(
                    types.Content(role="user", parts=[types.Part.from_text(text=t.text)])
                )
            elif t.role == "model":
                if t.raw is not None:
                    contents.append(t.raw)
                else:
                    parts = [types.Part.from_text(text=t.text)] if t.text else []
                    parts += [
                        types.Part.from_function_call(name=c.name, args=c.args)
                        for c in t.tool_calls
                    ]
                    contents.append(types.Content(role="model", parts=parts))
            else:
                contents.append(
                    types.Content(
                        role="user",
                        parts=[
                            *(
                                types.Part.from_function_response(
                                    name=r.name, response={"result": r.output}
                                )
                                for r in t.tool_results
                            ),
                            *([types.Part.from_text(text=t.text)] if t.text else []),
                        ],
                    )
                )
        decls = [
            types.FunctionDeclaration(
                name=t.name, description=t.description, parameters=to_gemini_schema(t.parameters)
            )
            for t in tools
        ]
        config = types.GenerateContentConfig(
            system_instruction=system,
            temperature=0,
            max_output_tokens=max_tokens or settings.llm_max_output_tokens,
            tools=[types.Tool(function_declarations=decls)] if decls else None,
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
        )
        resp, latency_ms = self._generate(contents, config)
        cand = (getattr(resp, "candidates", None) or [None])[0]
        content = getattr(cand, "content", None)
        out_parts: list[Any] = getattr(content, "parts", None) or []
        calls = [
            ToolCall(p.function_call.name, dict(p.function_call.args or {}))
            for p in out_parts
            if getattr(p, "function_call", None)
        ]
        text = "".join(
            p.text
            for p in out_parts
            if getattr(p, "text", None) and not getattr(p, "thought", False)
        )
        usage = getattr(resp, "usage_metadata", None)
        return StepResult(
            text=text,
            tool_calls=calls,
            raw=content,
            input_tokens=getattr(usage, "prompt_token_count", 0) or 0,
            output_tokens=getattr(usage, "candidates_token_count", 0) or 0,
            latency_ms=latency_ms,
        )

    def extract_json(
        self,
        system: str,
        user_text: str,
        images: list[Image] | None = None,
        json_schema: dict[str, Any] | None = None,
        max_tokens: int | None = None,
    ) -> LLMResult:
        from google.genai import types

        parts: list[Any] = [types.Part.from_text(text=user_text)]
        parts += [types.Part.from_bytes(data=b, mime_type=m) for m, b in images or []]
        config = types.GenerateContentConfig(
            system_instruction=system,
            temperature=0,
            max_output_tokens=max_tokens or settings.llm_max_output_tokens,
            response_mime_type="application/json",
            response_schema=to_gemini_schema(json_schema) if json_schema else None,
        )
        resp, latency_ms = self._generate(parts, config)
        text = resp.text or ""
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise LLMError("LLM returned invalid JSON") from exc
        usage = getattr(resp, "usage_metadata", None)
        return LLMResult(
            data=data,
            raw_text=text,
            input_tokens=getattr(usage, "prompt_token_count", 0) or 0,
            output_tokens=getattr(usage, "candidates_token_count", 0) or 0,
            latency_ms=latency_ms,
        )


def get_client() -> LLMClient:
    return GeminiClient()
