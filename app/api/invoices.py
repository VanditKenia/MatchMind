"""Invoice endpoints (TRD §8). Status changes go through core/workflow.py and are audited."""

import hashlib
import json
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    Header,
    HTTPException,
    Query,
    Request,
    UploadFile,
)
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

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
from core.db import models as m
from core.db import queries, repo
from core.demo import REPLAY_NOTE, DemoState, FallbackLLM, ReplayLLM, SampleSet
from core.email_draft import EmailError, draft_email, draft_from_template
from core.ingest import IngestError
from core.llm import LLMError
from core.models import ExceptionCode, Finding
from core.pipeline import create_received, fail_unexpected, run_pipeline
from core.workflow import Action, WorkflowError, check_action, check_reprocess

log = logging.getLogger(__name__)
router = APIRouter()

KNOWN_STATUSES = {
    "RECEIVED",
    "EXTRACTED",
    "AUTO_APPROVED",
    "EXCEPTION",
    "BLOCKED",
    "ON_HOLD",
    "APPROVED",
    "REJECTED",
}
REJECT_HTTP = {"type": 415, "size": 413, "pages": 422, "corrupt": 422, "demo": 403}
MEDIA = {".pdf": "application/pdf", ".png": "image/png", ".jpg": "image/jpeg"}


DEMO_ONLY_MESSAGE = "Demo mode: only the bundled sample invoices can be processed here."


class ActionRequest(BaseModel):
    action: Action
    comment: str | None = Field(default=None, max_length=2000)


def reviewer(x_reviewer: str | None = Header(default=None)) -> str:
    """Who is acting (SECURITY §4: single-user header, no auth yet). Sanitised for the audit log."""
    name = re.sub(r"[\x00-\x1f\x7f]", "", x_reviewer or "").strip()[:100]
    return name or "reviewer"


def _safe_name(name: str | None) -> str:
    base = re.split(r"[\\/]", name or "")[-1]
    return re.sub(r"[\x00-\x1f\x7f]", "", base)[:100] or "(unnamed)"


def _read_capped(f: UploadFile, cap: int) -> bytes | None:
    """Read at most cap bytes; None means the file is over the limit."""
    chunks: list[bytes] = []
    total = 0
    while chunk := f.file.read(1024 * 1024):
        total += len(chunk)
        if total > cap:
            return None
        chunks.append(chunk)
    return b"".join(chunks)


def _get(session: Session, invoice_id: str) -> m.Invoice:
    row = repo.get_invoice(session, invoice_id)
    if row is None:
        raise HTTPException(404, "Invoice not found.")
    return row


@dataclass
class DemoJob:
    """Per-invoice decisions made in the request (visitor IP, hourly caps) for the background job."""

    recordings: dict[str, dict[str, Any]]
    state: DemoState
    force_replay: bool


def client_ip(request: Request) -> str:
    """The visitor, as far as we can tell. Behind the host's proxy that is X-Forwarded-For, which a
    caller could spoof: the per-visitor cap is a courtesy, the global cap is what protects the key.
    """
    fwd = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
    return fwd or (request.client.host if request.client else "unknown")


def demo_job(
    request: Request, cfg: Settings, state: DemoState, recordings: dict[str, dict[str, Any]]
) -> DemoJob | None:
    if not cfg.demo_mode:
        return None
    force = (
        cfg.demo_force_cache
        or not state.live_available()
        or not state.allow("live", client_ip(request))
    )
    return DemoJob(recordings, state, force)


def _process(
    invoice_id: str,
    factory: SessionFactory,
    llm_factory: LLMFactory,
    cfg: Settings,
    demo: DemoJob | None = None,
) -> None:
    """Background job: own session, never raises (a crash blocks the invoice, generically)."""
    with factory() as session:
        try:
            row = repo.get_invoice(session, invoice_id)
            assert row is not None and row.file_path
            data = Path(row.file_path).read_bytes()
            if demo is None:
                run_pipeline(invoice_id, data, session, llm_factory(), cfg)
                return
            # Public demo: live model if allowed and healthy, else the recorded run for this sample.
            rec = demo.recordings.get(hashlib.sha256(data).hexdigest())
            live = None
            if not demo.force_replay:
                try:
                    live = llm_factory()
                except LLMError:
                    live = None  # e.g. no API key configured on the host
            llm = FallbackLLM(
                live, ReplayLLM(rec) if rec else None, demo.force_replay, demo.state.trip
            )
            run_pipeline(invoice_id, data, session, llm, cfg)
            if llm.used_replay:
                repo.add_note(session, invoice_id, REPLAY_NOTE)
        except Exception as exc:  # noqa: BLE001 - last line of defence for a background job
            log.error("processing %s failed: %s", invoice_id, type(exc).__name__)
            try:
                fail_unexpected(session, invoice_id)
            except Exception as exc2:  # noqa: BLE001
                log.error("could not mark %s failed: %s", invoice_id, type(exc2).__name__)


@router.post("/invoices", status_code=202)
def upload_invoices(
    request: Request,
    background: BackgroundTasks,
    files: list[UploadFile] = File(...),
    session: Session = Depends(get_session),
    factory: SessionFactory = Depends(get_session_factory),
    llm_factory: LLMFactory = Depends(get_llm_factory),
    cfg: Settings = Depends(get_cfg),
    state: DemoState = Depends(get_demo_state),
    samples: SampleSet = Depends(get_samples),
    recordings: dict[str, dict[str, Any]] = Depends(get_recordings),
) -> Any:
    if len(files) > cfg.max_files_per_upload:
        raise HTTPException(422, f"At most {cfg.max_files_per_upload} files per upload.")
    accepted: list[dict[str, str]] = []
    rejected: list[dict[str, str]] = []
    first_status = 0
    for f in files:
        name = _safe_name(f.filename)
        data = _read_capped(f, cfg.max_upload_mb * 1024 * 1024)
        try:
            if data is None:
                raise IngestError("size", f"File exceeds {cfg.max_upload_mb} MB.")
            if cfg.demo_mode and hashlib.sha256(data).hexdigest() not in samples.shas:
                # a public demo takes the bundled synthetic samples only
                rejected.append({"filename": name, "reason": "demo", "message": DEMO_ONLY_MESSAGE})
                first_status = first_status or REJECT_HTTP["demo"]
                continue
            invoice_id = create_received(data, session, cfg)  # type/size/page checks live here
        except IngestError as exc:
            rejected.append({"filename": name, "reason": exc.reason, "message": str(exc)})
            first_status = first_status or REJECT_HTTP[exc.reason]
            continue
        accepted.append({"id": invoice_id, "filename": name, "status": "RECEIVED"})
        background.add_task(
            _process,
            invoice_id,
            factory,
            llm_factory,
            cfg,
            demo_job(request, cfg, state, recordings),
        )
    if not accepted:
        raise HTTPException(
            first_status, {"message": "No file was accepted.", "rejected": rejected}
        )
    return JSONResponse({"invoices": accepted, "rejected": rejected}, status_code=202)


@router.get("/invoices")
def list_invoices(
    status: str | None = Query(None, description="One status or a comma-separated list"),
    vendor: str | None = Query(
        None, max_length=100, description="Vendor name contains, or vendor id"
    ),
    sort: Literal["severity", "amount", "age", "vendor"] = "severity",
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    session: Session = Depends(get_session),
) -> Any:
    statuses = [s.strip().upper() for s in status.split(",") if s.strip()] if status else None
    if statuses and (bad := set(statuses) - KNOWN_STATUSES):
        raise HTTPException(422, f"Unknown status: {sorted(bad)}")
    return queries.list_invoices(session, statuses, vendor, sort, limit, offset)


@router.get("/invoices/{invoice_id}")
def invoice_detail(invoice_id: str, session: Session = Depends(get_session)) -> Any:
    detail = queries.invoice_detail(session, invoice_id)
    if detail is None:
        raise HTTPException(404, "Invoice not found.")
    return detail


@router.get("/invoices/{invoice_id}/file")
def invoice_file(
    invoice_id: str, session: Session = Depends(get_session), cfg: Settings = Depends(get_cfg)
) -> Any:
    row = _get(session, invoice_id)
    path = Path(row.file_path or "").resolve()
    if not path.is_relative_to(Path(cfg.upload_dir).resolve()) or not path.is_file():
        raise HTTPException(404, "File not available.")  # also stops a tampered path escaping
    return FileResponse(
        path,
        media_type=MEDIA.get(path.suffix.lower(), "application/octet-stream"),
        headers={"X-Content-Type-Options": "nosniff", "Content-Disposition": "inline"},
    )


@router.post("/invoices/{invoice_id}/actions")
def invoice_action(
    invoice_id: str,
    body: ActionRequest,
    actor: str = Depends(reviewer),
    session: Session = Depends(get_session),
    cfg: Settings = Depends(get_cfg),
) -> Any:
    row = _get(session, invoice_id)
    try:
        target = check_action(row.status, body.action, body.comment, cfg)
    except WorkflowError as exc:
        raise HTTPException(exc.http_status, str(exc)) from exc
    previous = row.status
    comment = (body.comment or "").strip() or None
    if not repo.transition(session, invoice_id, previous, target, actor, body.action, comment):
        raise HTTPException(409, "The invoice changed while you were acting. Reload and retry.")
    return {"id": invoice_id, "status": target, "previous_status": previous, "actor": actor}


@router.post("/invoices/{invoice_id}/reprocess", status_code=202)
def reprocess(
    invoice_id: str,
    request: Request,
    background: BackgroundTasks,
    actor: str = Depends(reviewer),
    session: Session = Depends(get_session),
    factory: SessionFactory = Depends(get_session_factory),
    llm_factory: LLMFactory = Depends(get_llm_factory),
    cfg: Settings = Depends(get_cfg),
    state: DemoState = Depends(get_demo_state),
    recordings: dict[str, dict[str, Any]] = Depends(get_recordings),
) -> Any:
    row = _get(session, invoice_id)
    try:
        check_reprocess(row.status)
    except WorkflowError as exc:
        raise HTTPException(exc.http_status, str(exc)) from exc
    if not Path(row.file_path or "").is_file():
        raise HTTPException(410, "The original file is no longer available.")
    if not repo.transition(session, invoice_id, row.status, "RECEIVED", actor, "reprocess", None):
        raise HTTPException(409, "The invoice changed while you were acting. Reload and retry.")
    repo.clear_results(session, invoice_id)
    background.add_task(
        _process, invoice_id, factory, llm_factory, cfg, demo_job(request, cfg, state, recordings)
    )
    return {"id": invoice_id, "status": "RECEIVED"}


@router.post("/invoices/{invoice_id}/email-draft")
def email_draft(
    invoice_id: str,
    request: Request,
    actor: str = Depends(reviewer),
    session: Session = Depends(get_session),
    llm_factory: LLMFactory = Depends(get_llm_factory),
    cfg: Settings = Depends(get_cfg),
    state: DemoState = Depends(get_demo_state),
) -> Any:
    """Draft only: stored and returned, never sent."""
    row = _get(session, invoice_id)
    if not row.extracted_json or row.status in ("RECEIVED", "EXTRACTED"):
        raise HTTPException(409, "The invoice has not finished processing.")
    findings = [
        Finding(
            code=ExceptionCode(f.code),
            severity=f.severity or "WARN",
            line_no=f.line_no,  # type: ignore[arg-type]
            expected=f.expected,
            actual=f.actual,
            message=f.message or "",
        )
        for f in session.scalars(select(m.FindingRow).where(m.FindingRow.invoice_id == invoice_id))
    ]
    vendor = session.get(m.Vendor, row.vendor_id) if row.vendor_id else None
    extracted = json.loads(row.extracted_json)
    name = vendor.name if vendor else extracted["vendor_name"]
    number = row.invoice_number or extracted["invoice_number"]
    source, llm_result = "model", None
    use_live = not cfg.demo_mode or (
        not cfg.demo_force_cache
        and state.live_available()
        and state.allow("live", client_ip(request))
    )
    try:
        if not use_live:
            raise LLMError("demo: live model not used")
        draft, llm_result = draft_email(llm_factory(), name, number, row.po_number, findings)
    except (LLMError, EmailError) as exc:
        if cfg.demo_mode and (isinstance(exc, LLMError) or exc.http_status == 503):
            if use_live:
                state.trip()
            try:  # fixed wording around the same rule-written discrepancy list
                draft, source = (
                    draft_from_template(name, number, row.po_number, findings),
                    "template",
                )
            except EmailError as inner:
                raise HTTPException(inner.http_status, str(inner)) from inner
        elif isinstance(exc, EmailError):
            raise HTTPException(exc.http_status, str(exc)) from exc
        else:  # e.g. no API key configured
            raise HTTPException(503, "The email draft could not be generated right now.") from exc
    row.email_draft = json.dumps(draft)
    if llm_result is not None:
        session.add(  # counted in /metrics like every other model call
            m.AgentStep(
                invoice_id=invoice_id,
                step=0,
                tool_name="llm:email_draft",
                latency_ms=llm_result.latency_ms,
                input_tokens=llm_result.input_tokens,
                output_tokens=llm_result.output_tokens,
            )
        )
    session.commit()
    repo.log_event(session, invoice_id, actor, "email_draft", row.status)
    return {**draft, "to": vendor.email if vendor else None, "sent": False, "source": source}
