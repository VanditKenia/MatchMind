"""ingest -> extract -> agent -> rules -> decide -> persist.

The status is `decide_all(findings)` and nothing else. The LLM contributes extracted fields
(validated), an explanation and a PO suggestion; none of it can change a finding.

Split in two so the API can answer fast: `create_received` runs in the request (type/size/page
checks, store the file, insert a RECEIVED row) and `run_pipeline` does the slow work in the
background. Status moves RECEIVED -> EXTRACTED -> AUTO_APPROVED | EXCEPTION | BLOCKED.
"""

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from sqlalchemy.orm import Session

from core.agent.orchestrator import Orchestration, orchestrate
from core.config import Settings, settings
from core.db import repo
from core.decide import Status, decide_all
from core.extract import ExtractionResult, extract_invoice
from core.ingest import IngestError, ingest
from core.llm import LLMClient
from core.models import AgentStepRecord, AgentSummary, Finding
from core.models import ExceptionCode as C
from core.rules.base import finding
from core.tools.context import ToolContext

EXT = {"application/pdf": ".pdf", "image/png": ".png", "image/jpeg": ".jpg"}


@dataclass
class ProcessResult:
    invoice_id: str
    status: Status
    findings: list[Finding]
    extraction: ExtractionResult
    orchestration: Orchestration | None  # None when extraction failed
    suggested_po: str | None = None


def create_received(data: bytes, session: Session, cfg: Settings = settings) -> str:
    """Validate and store an upload, insert a RECEIVED row, return its id.

    Raises IngestError for unsupported type, size or page count (nothing is stored).
    """
    sha = hashlib.sha256(data).hexdigest()
    try:
        ext = EXT[ingest(data, cfg).mime]
    except IngestError as exc:
        if exc.reason != "corrupt":
            raise
        ext = ".pdf"  # only PDFs can be corrupt; extraction will report EXTRACTION_FAILED

    invoice_id = uuid4().hex
    upload_dir = Path(cfg.upload_dir)
    upload_dir.mkdir(parents=True, exist_ok=True)
    path = upload_dir / f"{invoice_id}{ext}"  # random name, never the client's
    path.write_bytes(data)
    # file_sha256 is UNIQUE: a re-upload keeps the original's hash, and is caught as a duplicate
    taken = repo.sha_taken(session, sha)
    repo.insert_received(session, invoice_id, str(path), None if taken else sha)
    return invoice_id


def _extraction_steps(extraction: ExtractionResult) -> list[AgentStepRecord]:
    """One trace row per extraction LLM call, so token and call counts are complete."""
    return [
        AgentStepRecord(
            step=0,
            tool_name="llm:extract",
            reasoning=extraction.method or None,
            latency_ms=c.latency_ms,
            input_tokens=c.input_tokens,
            output_tokens=c.output_tokens,
        )
        for c in extraction.llm_calls
    ]


def run_pipeline(
    invoice_id: str,
    data: bytes,
    session: Session,
    llm: LLMClient,
    cfg: Settings = settings,
) -> ProcessResult:
    sha = hashlib.sha256(data).hexdigest()
    extraction = extract_invoice(data, llm, cfg)
    inv = extraction.invoice
    ex_steps = _extraction_steps(extraction)
    if inv is None:
        decision = decide_all(extraction.findings)
        repo.save_result(
            session,
            invoice_id,
            None,
            None,
            decision.status,
            decision.findings,
            ex_steps,
            None,
            None,
        )
        return ProcessResult(invoice_id, decision.status, decision.findings, extraction, None)

    repo.set_status(session, invoice_id, "EXTRACTED")
    ctx = ToolContext(session, inv, invoice_id, sha, repo.load_priors(session, invoice_id), cfg)
    orch = orchestrate(ctx, llm, cfg)
    decision = decide_all([*extraction.findings, *orch.findings])

    summary = orch.agent.summary.model_copy(update={"suggested_po": orch.suggested_po})
    repo.save_result(
        session,
        invoice_id,
        inv,
        ctx.rule_context(),
        decision.status,
        decision.findings,
        [*ex_steps, *orch.agent.steps],
        summary.model_dump_json(),
        "\n".join(orch.notes) or None,
        from_status="EXTRACTED",
    )
    return ProcessResult(
        invoice_id, decision.status, decision.findings, extraction, orch, orch.suggested_po
    )


def fail_unexpected(session: Session, invoice_id: str) -> None:
    """Last resort when processing crashed: block the invoice with a generic reason."""
    session.rollback()
    findings = [finding(C.EXTRACTION_FAILED, "Processing failed unexpectedly; please reprocess.")]
    row = repo.get_invoice(session, invoice_id)
    repo.save_result(
        session,
        invoice_id,
        None,
        None,
        "BLOCKED",
        findings,
        [],
        None,
        None,
        from_status=row.status if row else "RECEIVED",
    )


def process_invoice(
    data: bytes, session: Session, llm: LLMClient, cfg: Settings = settings
) -> ProcessResult:
    """Synchronous convenience: create the row and run the whole pipeline."""
    return run_pipeline(create_received(data, session, cfg), data, session, llm, cfg)


def load_summary(raw: str | None) -> AgentSummary:
    """Parse invoices.agent_summary for the API/UI."""
    return AgentSummary(**json.loads(raw)) if raw else AgentSummary()
