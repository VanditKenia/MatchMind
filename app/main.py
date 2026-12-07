import logging

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.api import ask, config, invoices, metrics

log = logging.getLogger(__name__)

app = FastAPI(title="MatchMind", version="0.5.0")
app.include_router(invoices.router)
app.include_router(metrics.router)
app.include_router(ask.router)
app.include_router(config.router)


@app.exception_handler(Exception)
async def unhandled(request: Request, exc: Exception) -> JSONResponse:
    """No stack traces or internals to clients; the type is logged server-side only."""
    log.error("unhandled %s on %s %s", type(exc).__name__, request.method, request.url.path)
    return JSONResponse({"detail": "Internal server error."}, status_code=500)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
