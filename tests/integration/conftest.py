from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.deps import get_cfg, get_llm_factory, get_session_factory
from app.main import app
from core.config import Settings
from scripts.build_seed import build
from tests.fakes import FakeLLM, final

CONF_FIELDS = [
    "vendor_name",
    "invoice_number",
    "invoice_date",
    "currency",
    "subtotal",
    "total",
    "line_items",
]


@dataclass
class World:
    session: Session
    labels: dict[str, Any]
    inv_dir: Path
    cfg: Settings
    factory: Callable[[], Session]
    url: str = ""

    def file(self, inv_id: str) -> bytes:
        return (self.inv_dir / self.labels[inv_id]["file"]).read_bytes()

    def payload(self, inv_id: str) -> dict[str, Any]:
        """What a perfect extractor would return for this invoice (the label annotations)."""
        d = dict(self.labels[inv_id]["fields"])
        d["confidences"] = [{"field": f, "confidence": 0.95} for f in CONF_FIELDS]
        return d


@pytest.fixture
def world(tmp_path: Path) -> Iterator[World]:
    url = f"sqlite:///{tmp_path / 'db.sqlite'}"
    out = build(url, tmp_path / "inv", tmp_path / "labels")
    engine = create_engine(url, connect_args={"check_same_thread": False})
    session = Session(engine)
    cfg = Settings(upload_dir=str(tmp_path / "uploads"), llm_max_agent_steps=8)
    yield World(session, out["labels"], tmp_path / "inv", cfg, lambda: Session(engine), url)
    session.close()


OK = final(
    '{"summary": "Checked.", "suggested_po": null, "reviewer_hint": null, "email_needed": false}'
)
EMAIL = {
    "subject": "Invoice question",
    "intro": "Dear supplier, we reviewed your invoice.",
    "closing": "Kind regards, Accounts Payable",
}


class Api:
    def __init__(self, world: World, client: TestClient, llm: FakeLLM) -> None:
        self.world, self.client, self.llm = world, client, llm

    def upload(self, inv_id: str) -> str:
        data = self.world.file(inv_id)
        r = self.client.post(
            "/invoices", files=[("files", (f"{inv_id}.pdf", data, "application/pdf"))]
        )
        assert r.status_code == 202, r.text
        return str(r.json()["invoices"][0]["id"])

    def detail(self, invoice_id: str) -> dict[str, Any]:
        r = self.client.get(f"/invoices/{invoice_id}")
        assert r.status_code == 200
        return r.json()  # type: ignore[no-any-return]

    def act(
        self, invoice_id: str, action: str, comment: str | None = None, who: str = "priya"
    ) -> Any:
        return self.client.post(
            f"/invoices/{invoice_id}/actions",
            json={"action": action, "comment": comment},
            headers={"X-Reviewer": who},
        )

    def use_cfg(self, **over: Any) -> Settings:
        cfg = self.world.cfg.model_copy(update=over)
        app.dependency_overrides[get_cfg] = lambda: cfg
        return cfg


@pytest.fixture
def make_api(world: World) -> Iterator[Callable[..., Api]]:
    def build(*ids: str, extra: list[Any] | None = None, steps: int | None = None) -> Api:
        llm = FakeLLM(
            *[world.payload(i) for i in ids],
            *(extra or []),
            steps=[OK] * (steps if steps is not None else len(ids)),
        )
        app.dependency_overrides[get_session_factory] = lambda: world.factory
        app.dependency_overrides[get_llm_factory] = lambda: (lambda: llm)
        app.dependency_overrides[get_cfg] = lambda: world.cfg
        return Api(world, TestClient(app, raise_server_exceptions=False), llm)

    yield build
    app.dependency_overrides.clear()
