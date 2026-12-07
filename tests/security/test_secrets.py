"""CLAUDE.md rule 7 / SECURITY T9: the API key never appears in logs, errors, responses or the repo."""

import io
import logging
import re
import subprocess
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from app.deps import get_llm_factory, get_ro_connect
from app.main import app
from core.ask import make_ro_connect
from core.config import Settings
from core.llm import GeminiClient, LLMError
from core.safelog import RedactSecrets, install_redaction
from tests.fakes import FakeLLM
from tests.integration.conftest import Api, World

KEY = "AIzaSyFAKE-test-key-0123456789abcdefghij"  # not a real key
MakeApi = Callable[..., Api]


@pytest.fixture(autouse=True)
def fake_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("core.config.settings.gemini_api_key", KEY)
    monkeypatch.setattr("core.llm.settings.gemini_api_key", KEY)


class ApiError(Exception):
    def __init__(self, code: int, msg: str) -> None:
        super().__init__(msg)
        self.code = code


class Models:
    def __init__(self, *outcomes: Exception) -> None:
        self.outcomes = list(outcomes)

    def generate_content(self, **_: Any) -> Any:
        raise self.outcomes.pop(0)


def test_the_key_is_not_shown_when_settings_are_printed() -> None:
    s = Settings(gemini_api_key=KEY)
    assert KEY not in repr(s) and KEY not in str(s)


def test_sdk_errors_that_echo_the_key_are_redacted_in_the_message(
    caplog: pytest.LogCaptureFixture,
) -> None:
    for code in (400, 429, 503):
        models = Models(*[ApiError(code, f"request to ...?key={KEY} failed")] * 4)
        client = GeminiClient(client=SimpleNamespace(models=models), sleep=lambda _: None)
        with caplog.at_level(logging.DEBUG), pytest.raises(LLMError) as e:
            client.extract_json("sys", "user")
        assert KEY not in str(e.value) and "<redacted>" in str(e.value)
    assert KEY not in caplog.text


def test_a_missing_key_error_names_the_variable_not_a_value(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("core.llm.settings.gemini_api_key", "")
    with pytest.raises(LLMError) as e:
        GeminiClient(api_key="")
    assert "GEMINI_API_KEY" in str(e.value) and KEY not in str(e.value)


def test_the_log_filter_scrubs_messages_args_and_tracebacks() -> None:
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.addFilter(RedactSecrets())
    handler.setFormatter(logging.Formatter("%(message)s"))
    log = logging.getLogger("test.secrets")
    log.handlers, log.propagate = [handler], False
    log.setLevel(logging.DEBUG)
    log.error("plain %s", KEY)
    log.error(f"fstring {KEY}")
    try:
        raise RuntimeError(f"boom {KEY}")
    except RuntimeError:
        log.exception("while calling the model")
    out = stream.getvalue()
    assert (
        KEY not in out and out.count("[redacted]") >= 3 and "RuntimeError" in out
    )  # traceback kept, key gone


def test_the_server_start_up_installs_the_filter_on_its_handlers() -> None:
    root = logging.getLogger()
    handler = logging.StreamHandler(io.StringIO())
    root.addHandler(handler)
    try:
        install_redaction()
        install_redaction()  # idempotent
        assert sum(isinstance(f, RedactSecrets) for f in handler.filters) == 1
    finally:
        root.removeHandler(handler)


def leaky_llm() -> Any:
    raise LLMError(f"upstream said: invalid key {KEY}")


def test_no_api_response_leaks_the_key(
    make_api: MakeApi, world: World, caplog: pytest.LogCaptureFixture
) -> None:
    api = make_api("gst_009", extra=[LLMError(f"bad key {KEY}")] * 2)
    app.dependency_overrides[get_ro_connect] = lambda: make_ro_connect(world.url)
    sid = api.upload("gst_009")
    with caplog.at_level(logging.DEBUG):
        responses = [
            api.client.post(
                f"/invoices/{sid}/email-draft"
            ),  # the model fails with the key in its message
            api.client.post("/ask", json={"question": "how many invoices?"}),
            api.client.get("/config"),
            api.client.get("/health"),
            api.client.get(f"/invoices/{sid}"),
            api.client.get("/metrics"),
            api.client.get("/openapi.json"),
        ]
        app.dependency_overrides[get_llm_factory] = lambda: leaky_llm  # the factory itself fails
        responses.append(api.client.post("/ask", json={"question": "again"}))
        responses.append(
            api.client.post(
                "/invoices", files=[("files", ("x.pdf", world.file("gst_001"), "application/pdf"))]
            )
        )
    for r in responses:
        assert KEY not in r.text and "AIza" not in r.text, (r.request.url, r.status_code)
    assert [r.status_code for r in responses[:2]] == [503, 503]
    assert KEY not in caplog.text


def test_a_background_crash_blocks_the_invoice_without_leaking(
    make_api: MakeApi, world: World, caplog: pytest.LogCaptureFixture
) -> None:
    api = make_api()
    app.dependency_overrides[get_llm_factory] = lambda: leaky_llm
    with caplog.at_level(logging.DEBUG):
        sid = api.upload("gst_001")
    d = api.client.get(f"/invoices/{sid}")
    assert d.json()["status"] == "BLOCKED" and KEY not in d.text and KEY not in caplog.text


def test_an_unhandled_server_error_is_generic(
    make_api: MakeApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    api = make_api()
    monkeypatch.setattr(
        "core.db.queries.metrics", lambda s: (_ for _ in ()).throw(RuntimeError(f"crash {KEY}"))
    )
    r = api.client.get("/metrics")
    assert (
        r.status_code == 500
        and r.json() == {"detail": "Internal server error."}
        and KEY not in r.text
    )


def test_the_fake_llm_cannot_see_the_key_in_any_prompt(make_api: MakeApi, world: World) -> None:
    api = make_api("gst_001", extra=[{"sql": "SELECT 1 FROM v_invoices"}])
    app.dependency_overrides[get_ro_connect] = lambda: make_ro_connect(world.url)
    api.upload("gst_001")
    api.client.post("/ask", json={"question": "count"})
    llm: FakeLLM = api.llm
    assert all(KEY not in c.system + c.user_text for c in llm.calls)
    assert all(KEY not in s.system + "".join(t.text for t in s.turns) for s in llm.step_calls)


# ---- the repository itself ------------------------------------------------------------------

ROOT = Path(__file__).resolve().parent.parent.parent
SKIP_DIRS = {
    ".git",
    "data",
    ".venv",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    "node_modules",
    ".coverage",
}
KEY_PATTERNS = [
    r"AIza[0-9A-Za-z_\-]{30,}",
    r"\bAQ\.[A-Za-z0-9_\-]{20,}",
    r"\bsk-[A-Za-z0-9_\-]{20,}",
]


def repo_files() -> list[Path]:
    try:
        out = subprocess.run(
            ["git", "ls-files"], capture_output=True, text=True, cwd=ROOT, check=True
        ).stdout.split("\n")
        tracked = [ROOT / p for p in out if p]
        if tracked:
            return [p for p in tracked if p.is_file()]
    except (OSError, subprocess.CalledProcessError):
        pass
    return [
        p
        for p in ROOT.rglob("*")
        if p.is_file() and not (set(p.relative_to(ROOT).parts) & SKIP_DIRS) and p.name != ".env"
    ]


def test_no_key_like_string_in_any_tracked_file() -> None:
    allowed = {"test_secrets.py"}  # this file holds an obviously fake key pattern
    hits = []
    for p in repo_files():
        if p.suffix in {".png", ".gif", ".jpg", ".pdf", ".svg"} or p.name in allowed:
            continue
        text = p.read_text(encoding="utf-8", errors="ignore")
        if any(re.search(pat, text) for pat in KEY_PATTERNS):
            hits.append(str(p.relative_to(ROOT)))
        for m in re.finditer(
            r"(?im)^[ \t]*[A-Z_]*API_KEY[ \t]*=[ \t]*[\"']?([A-Za-z0-9_\-.]{16,})", text
        ):
            hits.append(f"{p.relative_to(ROOT)}: {m.group(0)[:20]}…")
    assert not hits, hits


def test_env_example_has_an_empty_key_and_env_files_are_ignored() -> None:
    example = (ROOT / ".env.example").read_text(encoding="utf-8")
    assert re.search(r"(?m)^GEMINI_API_KEY=\s*$", example)
    ignore = (ROOT / ".gitignore").read_text(encoding="utf-8").split()
    assert ".env" in ignore and "data/" in ignore
    tracked = {p.name for p in repo_files()}
    assert ".env" not in tracked
