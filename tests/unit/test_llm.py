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
