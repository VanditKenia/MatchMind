"""GeminiClient with a stubbed SDK client: retry/backoff logic only, no network."""

from types import SimpleNamespace
from typing import Any

import pytest

from core.llm import GeminiClient, LLMError


class ApiError(Exception):
    def __init__(self, code: int, msg: str = "") -> None:
        super().__init__(msg or f"{code} error")
        self.code = code


class StubModels:
    def __init__(self, *outcomes: Any) -> None:
        self.outcomes = list(outcomes)
        self.calls = 0
        self.config: Any = None

    def generate_content(self, model: str, contents: Any, config: Any) -> Any:
        self.calls += 1
        self.config = config
        o = self.outcomes.pop(0)
        if isinstance(o, Exception):
            raise o
        return o


def ok(text: str = '{"a": 1}') -> Any:
    usage = SimpleNamespace(prompt_token_count=11, candidates_token_count=7)
    return SimpleNamespace(text=text, usage_metadata=usage)


def client(*outcomes: Any) -> tuple[GeminiClient, StubModels, list[float]]:
    models = StubModels(*outcomes)
    sleeps: list[float] = []
    c = GeminiClient(client=SimpleNamespace(models=models), sleep=sleeps.append)
    return c, models, sleeps


def test_success_returns_parsed_json_and_usage() -> None:
    c, m, _ = client(ok())
    r = c.extract_json("sys", "user", json_schema={"type": "object"})
    assert r.data == {"a": 1} and (r.input_tokens, r.output_tokens) == (11, 7)
    assert m.config.temperature == 0 and m.config.response_mime_type == "application/json"
    assert m.config.system_instruction == "sys"


def test_429_is_retried_with_backoff_then_succeeds() -> None:
    c, m, sleeps = client(ApiError(429), ApiError(429), ok())
    assert c.extract_json("s", "u").data == {"a": 1}
    assert m.calls == 3 and sleeps == [2.0, 4.0]


def test_server_retry_delay_is_honoured() -> None:
    c, _, sleeps = client(ApiError(429, "quota exceeded, retry in 12.5s"), ok())
    c.extract_json("s", "u")
    assert sleeps == [13.5]


def test_retries_exhausted_raises_llm_error() -> None:
    c, m, _ = client(*[ApiError(429)] * 4)
    with pytest.raises(LLMError):
        c.extract_json("s", "u")
    assert m.calls == 4  # first try + 3 retries


def test_client_errors_are_not_retried() -> None:
    c, m, sleeps = client(ApiError(400))
    with pytest.raises(LLMError):
        c.extract_json("s", "u")
    assert m.calls == 1 and sleeps == []


def test_invalid_json_raises_llm_error() -> None:
    c, _, _ = client(ok("not json"))
    with pytest.raises(LLMError):
        c.extract_json("s", "u")


def test_missing_key_is_a_clear_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("core.llm.settings.gemini_api_key", "")
    with pytest.raises(LLMError, match="GEMINI_API_KEY"):
        GeminiClient(api_key="")


# --- generate_step (tool calling) ---
from core.llm import ToolCall, ToolResult, ToolSpec, Turn

SPEC = ToolSpec(
    "get_vendor",
    "d",
    {"type": "object", "properties": {"name": {"type": "string"}}, "required": []},
)


class RecordingModels(StubModels):
    def generate_content(self, model: str, contents: Any, config: Any) -> Any:
        self.last_contents = contents
        return super().generate_content(model, contents, config)


def tool_resp(*calls: tuple[str, dict[str, Any]], text: str | None = None) -> Any:
    parts = [
        SimpleNamespace(function_call=SimpleNamespace(name=n, args=a), text=None) for n, a in calls
    ]
    if text:
        parts.append(SimpleNamespace(function_call=None, text=text))
    usage = SimpleNamespace(prompt_token_count=40, candidates_token_count=9)
    return SimpleNamespace(
        candidates=[SimpleNamespace(content=SimpleNamespace(parts=parts))], usage_metadata=usage
    )


def test_generate_step_returns_tool_calls_and_keeps_the_raw_turn() -> None:
    models = RecordingModels(tool_resp(("get_vendor", {"name": "Acme"})))
    c = GeminiClient(client=SimpleNamespace(models=models), sleep=lambda _: None)
    r = c.generate_step("sys", [Turn("user", "go")], [SPEC])
    assert r.tool_calls == [ToolCall("get_vendor", {"name": "Acme"})]
    assert r.raw is not None and r.input_tokens == 40 and r.text == ""
    assert models.config.automatic_function_calling.disable is True
    assert models.config.temperature == 0 and models.config.system_instruction == "sys"


def test_generate_step_final_text_and_replay_of_raw_model_turn() -> None:
    models = RecordingModels(tool_resp(text='{"summary": "ok"}'))
    c = GeminiClient(client=SimpleNamespace(models=models), sleep=lambda _: None)
    raw = object()  # stands in for the provider's own model content (thought signatures)
    turns = [
        Turn("user", "go"),
        Turn("model", "", [ToolCall("get_vendor", {"name": "A"})], raw=raw),
        Turn("tool", tool_results=[ToolResult("get_vendor", {"result": None})]),
    ]
    r = c.generate_step("sys", turns, [SPEC])
    assert r.text == '{"summary": "ok"}' and r.tool_calls == []
    assert models.last_contents[1] is raw  # replayed untouched
    assert models.last_contents[2].parts[0].function_response.name == "get_vendor"


def test_generate_step_retries_429_like_extract_json() -> None:
    models = RecordingModels(ApiError(429), tool_resp(text="done"))
    sleeps: list[float] = []
    c = GeminiClient(client=SimpleNamespace(models=models), sleep=sleeps.append)
    assert c.generate_step("s", [Turn("user", "x")], [SPEC]).text == "done"
    assert sleeps == [2.0]


def test_generate_step_without_tools_sends_none_and_tool_turn_text_is_kept() -> None:
    models = RecordingModels(tool_resp(text='{"summary": "ok"}'))
    c = GeminiClient(client=SimpleNamespace(models=models), sleep=lambda _: None)
    turns = [
        Turn("user", "go"),
        Turn("model", "", [ToolCall("get_vendor", {})], raw=object()),
        Turn("tool", text="Answer now.", tool_results=[ToolResult("get_vendor", {"result": None})]),
    ]
    assert c.generate_step("sys", turns, []).text == '{"summary": "ok"}'
    assert models.config.tools is None
    parts = models.last_contents[2].parts
    assert parts[0].function_response.name == "get_vendor" and parts[1].text == "Answer now."


def test_a_daily_quota_429_is_not_retried() -> None:
    quota = ApiError(
        429,
        "You exceeded your current quota ... Generate content requests per day limit exceeded on Free Tier",
    )
    c, m, sleeps = client(quota)
    with pytest.raises(LLMError):
        c.extract_json("s", "u")
    assert m.calls == 1 and sleeps == []  # waiting 60 s three times cannot help: it resets in hours
    c2, m2, _s2 = client(
        ApiError(429, "rate limit per minute"), ok()
    )  # a per-minute 429 still retries
    assert c2.extract_json("s", "u").data == {"a": 1} and m2.calls == 2
