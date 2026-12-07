"""FastAPI dependencies. Tests override `get_session_factory` and `get_llm_factory`."""

import sqlite3
from collections.abc import Callable, Iterator

from fastapi import Depends
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import Session, sessionmaker

from core.ask import make_ro_connect
from core.config import Settings, settings
from core.db.session import ensure_views, init_db
from core.llm import LLMClient, get_client

SessionFactory = Callable[[], Session]
LLMFactory = Callable[[], LLMClient]
ROConnect = Callable[[], sqlite3.Connection]

_factory: SessionFactory | None = None


def get_session_factory() -> SessionFactory:
    global _factory
    if _factory is None:
        sqlite = settings.db_url.startswith("sqlite")
        engine = create_engine(
            settings.db_url, connect_args={"check_same_thread": False} if sqlite else {}
        )
        if not inspect(engine).has_table("invoices"):  # first run without `make seed`
            init_db(engine)
        else:
            ensure_views(engine)  # databases seeded before Phase 7 lack the Ask views
        _factory = sessionmaker(engine)
    return _factory


def get_session(factory: SessionFactory = Depends(get_session_factory)) -> Iterator[Session]:
    with factory() as session:
        yield session


def get_llm_factory() -> LLMFactory:
    return get_client


def get_ro_connect() -> ROConnect:
    """Read-only (mode=ro) connections, used only by /ask."""
    return make_ro_connect(settings.db_url)


def get_cfg() -> Settings:
    return settings
