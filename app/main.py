import logging
import shutil
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.api import ask, config, demo, invoices, metrics
from app.deps import get_session_factory
from core.config import settings
from core.safelog import install_redaction

log = logging.getLogger(__name__)


def _snapshot_for_demo() -> None:
    """In demo mode keep a copy of the freshly seeded database, which /demo/reset restores."""
    if not settings.demo_mode:
        return
    snapshot = Path(settings.demo_snapshot)
    if not snapshot.exists():
        snapshot.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(settings.db_url.removeprefix("sqlite:///"), snapshot)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    """Prepare the database once at start-up (tables on a first run, the Ask views on an older
    file), so every endpoint, including /ask which opens its own read-only connection, sees it."""
    install_redaction()
    get_session_factory()
    _snapshot_for_demo()
    yield


app = FastAPI(title="MatchMind", version="0.7.0", lifespan=lifespan)
app.include_router(invoices.router)
app.include_router(metrics.router)
app.include_router(ask.router)
app.include_router(config.router)
app.include_router(demo.router)


@app.exception_handler(Exception)
async def unhandled(request: Request, exc: Exception) -> JSONResponse:
    """No stack traces or internals to clients; the type is logged server-side only."""
    log.error("unhandled %s on %s %s", type(exc).__name__, request.method, request.url.path)
    return JSONResponse({"detail": "Internal server error."}, status_code=500)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
