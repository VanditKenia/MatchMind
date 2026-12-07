"""Public-demo endpoints. Every one of them is a 404 unless DEMO_MODE is on."""

import shutil
import threading
import time
from pathlib import Path
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.invoices import _process, client_ip, demo_job
from app.deps import (
    LLMFactory,
    SessionFactory,
    get_cfg,
    get_demo_state,
    get_llm_factory,
    get_recordings,
    get_samples,
    get_session,
    get_session_factory,
)
from core.config import Settings
from core.demo import DemoState, SampleSet
from core.pipeline import create_received

MAX_PER_REQUEST = 6
RESET_COOLDOWN_S = 30.0


def require_demo(cfg: Settings = Depends(get_cfg)) -> None:
    if not cfg.demo_mode:
        raise HTTPException(404, "Not found.")


router = APIRouter(prefix="/demo", dependencies=[Depends(require_demo)])


@router.get("/samples")
def list_samples(samples: SampleSet = Depends(get_samples)) -> Any:
    return [{"name": s.name, "title": s.title} for s in samples.samples]


class ProcessRequest(BaseModel):
    names: list[str] = Field(min_length=1, max_length=MAX_PER_REQUEST)


@router.post("/process", status_code=202)
def process_samples(
    body: ProcessRequest,
    request: Request,
    background: BackgroundTasks,
    session: Session = Depends(get_session),
    factory: SessionFactory = Depends(get_session_factory),
    llm_factory: LLMFactory = Depends(get_llm_factory),
    cfg: Settings = Depends(get_cfg),
    state: DemoState = Depends(get_demo_state),
    samples: SampleSet = Depends(get_samples),
    recordings: dict[str, dict[str, Any]] = Depends(get_recordings),
) -> Any:
    """Process bundled sample invoices by name. Names are looked up in the bundled set; a client
    never supplies bytes or a path here."""
    unknown = [n for n in body.names if n not in samples.by_name]
    if unknown:
        raise HTTPException(422, "Unknown sample invoice.")
    accepted = []
    for name in body.names:
        data = (Path(cfg.demo_sample_dir) / samples.by_name[name].name).read_bytes()
        invoice_id = create_received(data, session, cfg)
        accepted.append({"id": invoice_id, "filename": name, "status": "RECEIVED"})
        background.add_task(
            _process,
            invoice_id,
            factory,
            llm_factory,
            cfg,
            demo_job(request, cfg, state, recordings),
        )
    return JSONResponse({"invoices": accepted, "rejected": []}, status_code=202)


_reset_lock = threading.Lock()
_last_reset: dict[str, float] = {}


@router.post("/reset")
def reset_demo(
    request: Request,
    session: Session = Depends(get_session),
    cfg: Settings = Depends(get_cfg),
) -> Any:
    """Restore the seeded sandbox. Visitors share one database, so a re-processed sample would be
    flagged as a duplicate of an earlier visitor's: this wipes the sandbox back to its start."""
    ip = client_ip(request)
    now = time.monotonic()
    with _reset_lock:
        if now - _last_reset.get(ip, -RESET_COOLDOWN_S) < RESET_COOLDOWN_S:
            raise HTTPException(429, "Please wait a moment before resetting again.")
        snapshot = Path(cfg.demo_snapshot)
        if not snapshot.exists():
            raise HTTPException(409, "No snapshot to restore.")
        engine = session.get_bind()
        live = Path(str(engine.url.database))  # type: ignore[union-attr]
        session.close()
        engine.dispose()  # drop pooled connections so the file can be replaced
        shutil.copyfile(snapshot, live)
        uploads = Path(cfg.upload_dir)
        if uploads.is_dir():
            for f in uploads.iterdir():
                if f.is_file():
                    f.unlink()
        _last_reset[ip] = now
    return {"reset": True}
