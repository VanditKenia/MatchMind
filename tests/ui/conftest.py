"""UI tests: Streamlit AppTest drives the real pages; the UI's HTTP client is pointed at the real
FastAPI app (Starlette TestClient) backed by the seeded DB and a scripted LLM. No network."""

from collections.abc import Callable, Iterator
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from matchmind_ui import client, widgets
from streamlit.testing.v1 import AppTest

from app.deps import get_cfg, get_llm_factory, get_ro_connect, get_session_factory
from app.main import app
from core.ask import make_ro_connect
from core.config import Settings
from tests.fakes import FakeLLM, final
from tests.integration.conftest import World, world  # noqa: F401  (re-exported fixture)

OK = final(
    '{"summary": "Checked.", "suggested_po": null, "reviewer_hint": null, "email_needed": false}'
)
EMAIL = {
    "subject": "Invoice question",
    "intro": "Dear supplier, we reviewed your invoice.",
    "closing": "Kind regards, Accounts Payable",
}


class Stack:
    def __init__(self, world: World, tc: TestClient, llm: FakeLLM) -> None:  # noqa: F811
        self.world, self.tc, self.llm = world, tc, llm

    def upload(self, inv_id: str) -> str:
        r = self.tc.post(
            "/invoices",
            files=[("files", (f"{inv_id}.pdf", self.world.file(inv_id), "application/pdf"))],
        )
        assert r.status_code == 202, r.text
        return str(r.json()["invoices"][0]["id"])

    def detail(self, invoice_id: str) -> dict[str, Any]:
        return self.tc.get(f"/invoices/{invoice_id}").json()  # type: ignore[no-any-return]

    def use_cfg(self, **over: Any) -> None:
        cfg: Settings = self.world.cfg.model_copy(update=over)
        app.dependency_overrides[get_cfg] = lambda: cfg


@pytest.fixture
def make_stack(world: World) -> Iterator[Callable[..., Stack]]:  # noqa: F811
    def build(
        *ids: str, payloads: dict[str, dict[str, Any]] | None = None, extra: list[Any] | None = None
    ) -> Stack:
        pay = [(payloads or {}).get(i) or world.payload(i) for i in ids]
        llm = FakeLLM(*pay, *(extra or []), steps=[OK] * len(ids))
        app.dependency_overrides[get_session_factory] = lambda: world.factory
        app.dependency_overrides[get_llm_factory] = lambda: (lambda: llm)
        app.dependency_overrides[get_cfg] = lambda: world.cfg
        app.dependency_overrides[get_ro_connect] = lambda: make_ro_connect(world.url)
        tc = TestClient(app, raise_server_exceptions=False)
        client.set_http_client(tc)
        widgets.AUTO_REFRESH = False  # a "processing" page stays inspectable
        widgets.POLL_SECONDS = 0
        return Stack(world, tc, llm)

    yield build
    app.dependency_overrides.clear()
    client.set_http_client(None)
    widgets.AUTO_REFRESH = True
    widgets.POLL_SECONDS = 2.0


def run_page(page: str, **state: Any) -> AppTest:
    at = AppTest.from_file(f"ui/{page}", default_timeout=30)
    for k, v in state.items():
        at.session_state[k] = v
    return at.run()


def texts(at: AppTest) -> str:
    """Everything a person would read on the page (markdown, text, captions, alerts, buttons)."""
    parts: list[str] = []
    for kind in (
        "markdown",
        "text",
        "caption",
        "info",
        "success",
        "warning",
        "error",
        "subheader",
        "title",
        "toast",
    ):
        parts += [str(e.value) for e in getattr(at, kind)]
    parts += [b.label for b in at.button]
    return "\n".join(parts)


def down_client() -> httpx.Client:
    def boom(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    return httpx.Client(base_url="http://api.invalid", transport=httpx.MockTransport(boom))
