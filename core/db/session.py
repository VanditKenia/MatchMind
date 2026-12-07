from pathlib import Path

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import Session

from core.config import settings

SCHEMA = Path(__file__).with_name("schema.sql")


def get_engine(url: str | None = None) -> Engine:
    return create_engine(url or settings.db_url)


def init_db(engine: Engine) -> None:
    """Create all tables from schema.sql. Caller starts from a fresh file."""
    with engine.begin() as conn:
        for stmt in SCHEMA.read_text().split(";"):
            if stmt.strip():
                conn.execute(text(stmt))


def get_session(engine: Engine | None = None) -> Session:
    return Session(engine or get_engine())
