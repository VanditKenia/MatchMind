from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from core.config import Settings
from scripts.build_seed import build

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
    yield World(session, out["labels"], tmp_path / "inv", cfg, lambda: Session(engine))
    session.close()
