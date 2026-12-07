"""FastAPI dependencies. Tests override `get_session_factory` and `get_llm_factory`."""

import sqlite3
from collections.abc import Callable, Iterator
from functools import lru_cache
from pathlib import Path
from typing import Any

from fastapi import Depends
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import Session, sessionmaker

from core.ask import make_ro_connect
from core.config import Settings, settings
from core.db.session import ensure_views, init_db
from core.demo import DemoState, SampleSet, load_ask_cache, load_recordings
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


# ---- public demo (DEMO_MODE) -------------------------------------------------------------

_demo_state: DemoState | None = None


def get_demo_state(cfg: Settings = Depends(get_cfg)) -> DemoState:
    """One set of hourly counters for the whole process."""
    global _demo_state
    if _demo_state is None:
        _demo_state = DemoState(
            cfg.demo_max_live_per_hour, cfg.demo_max_ask_per_hour, cfg.demo_max_per_ip_per_hour
        )
    return _demo_state


@lru_cache(maxsize=8)
def _samples(sample_dir: str, labels_dir: str) -> SampleSet:
    return SampleSet(Path(sample_dir), Path(labels_dir))


@lru_cache(maxsize=8)
def _recordings(cache_dir: str) -> dict[str, dict[str, Any]]:
    return load_recordings(Path(cache_dir))


@lru_cache(maxsize=8)
def _ask_recordings(cache_dir: str) -> dict[str, str]:
    return load_ask_cache(Path(cache_dir))


def get_samples(cfg: Settings = Depends(get_cfg)) -> SampleSet:
    return (
        _samples(cfg.demo_sample_dir, cfg.demo_labels_dir)
        if cfg.demo_mode
        else SampleSet(None, Path())
    )


def get_recordings(cfg: Settings = Depends(get_cfg)) -> dict[str, dict[str, Any]]:
    return _recordings(cfg.demo_cache_dir) if cfg.demo_mode else {}


def get_ask_recordings(cfg: Settings = Depends(get_cfg)) -> dict[str, str]:
    return _ask_recordings(cfg.demo_cache_dir) if cfg.demo_mode else {}
