from pathlib import Path

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import Session

from core.config import settings

HERE = Path(__file__).parent
SCHEMA = HERE / "schema.sql"
VIEWS = HERE / "views.sql"  # the read-only surface for "Ask your invoices"


def get_engine(url: str | None = None) -> Engine:
    return create_engine(url or settings.db_url)


def _run_script(engine: Engine, path: Path) -> None:
    with engine.begin() as conn:
        for stmt in path.read_text(encoding="utf-8").split(";"):
            if stmt.strip():
                conn.execute(text(stmt))


def init_db(engine: Engine) -> None:
    """Create all tables and views. Caller starts from a fresh file."""
    _run_script(engine, SCHEMA)
    _run_script(engine, VIEWS)


def ensure_views(engine: Engine) -> None:
    """Add the Ask views to a database created before they existed (idempotent)."""
    _run_script(engine, VIEWS)


def get_session(engine: Engine | None = None) -> Session:
    return Session(engine or get_engine())
