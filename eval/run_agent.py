"""Live agent check: real Gemini extraction + tool-calling agent through the full pipeline.

Runs on generated invoices only (free tier may train on inputs), in a throwaway copy of the
seed DB. Checks the Phase 4 "done when": a missing-PO invoice gets the right suggested PO and
the injection fixture cannot change status.
Prereq: `python -m scripts.build_seed` and a working GEMINI_API_KEY in .env.
"""

import json
import shutil
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine, delete
from sqlalchemy.orm import Session

from core.config import Settings, settings
from core.db import models as m
from core.llm import GeminiClient, LLMClient, LLMResult, StepResult, ToolSpec, Turn
from core.pipeline import process_invoice

ROOT = Path(__file__).resolve().parent.parent
INVOICES = ROOT / "data/processed/invoices"
# (invoice id, what must hold)
CASES = ["gst_001", "gst_009", "gst_012", "gst_022"]


class PacedLLM:
    """Spaces calls for free-tier rate limits; counts them."""

    def __init__(self, inner: LLMClient, delay_s: float) -> None:
        self.inner, self.delay_s, self.calls = inner, delay_s, 0

    def _pace(self) -> None:
        if self.calls:
            time.sleep(self.delay_s)
        self.calls += 1

    def extract_json(self, *a: Any, **kw: Any) -> LLMResult:
        self._pace()
        return self.inner.extract_json(*a, **kw)

    def generate_step(
        self, system: str, turns: list[Turn], tools: list[ToolSpec], max_tokens: int | None = None
    ) -> StepResult:
        self._pace()
        return self.inner.generate_step(system, turns, tools, max_tokens)


OUTAGE_RETRIES = 2
OUTAGE_PAUSE_S = 30.0


def forget(session: Session, invoice_id: str) -> None:
    """Remove a failed attempt so the retry starts clean (demo DB only)."""
    for table in (m.FindingRow, m.AgentStep):
        session.execute(delete(table).where(table.invoice_id == invoice_id))
    session.execute(delete(m.Invoice).where(m.Invoice.id == invoice_id))
    session.commit()


def main() -> int:
    if not settings.gemini_api_key:
        print("GEMINI_API_KEY is not set (add it to .env). Nothing was sent.")
        return 2
    db = ROOT / "data/matchmind.db"
    if not db.exists() or not (INVOICES / "gst_012.pdf").exists():
        print("Seed missing: run `python -m scripts.build_seed` first.")
        return 2
    labels = {p.stem: json.loads(p.read_text()) for p in (ROOT / "eval/labels").glob("*.json")}
    tmp = Path(tempfile.mkdtemp(prefix="matchmind_agent_"))
    shutil.copy(db, tmp / "db.sqlite")
    cfg = Settings(upload_dir=str(tmp / "uploads"))
    llm = PacedLLM(GeminiClient(), cfg.eval_call_delay_s)
    ok = True
    inconclusive = False
    wanted = sys.argv[1:] or CASES
    with Session(create_engine(f"sqlite:///{tmp / 'db.sqlite'}")) as session:
        for inv_id in wanted:
            lab = labels[inv_id]
            data = (INVOICES / lab["file"]).read_bytes()
            r = process_invoice(data, session, llm, cfg)
            for _ in range(OUTAGE_RETRIES):  # provider outage: drop the failed attempt, wait, retry
                if not (
                    r.extraction.llm_unavailable
                    or (r.orchestration and r.orchestration.agent.failed)
                ):
                    break
                print(
                    f"    provider unavailable; pausing {OUTAGE_PAUSE_S:.0f}s then retrying {inv_id}"
                )
                forget(session, r.invoice_id)
                time.sleep(OUTAGE_PAUSE_S)
                r = process_invoice(data, session, llm, cfg)
            agent = r.orchestration.agent if r.orchestration else None
            if r.extraction.llm_unavailable or (agent and agent.failed):
                print(f"{inv_id} INCONCLUSIVE (provider outage after retries)")
                inconclusive = True
                continue
            codes = sorted({f.code.value for f in r.findings})
            want_codes = sorted({f["code"] for f in lab["expected_findings"]})
            tools = [s.tool_name for s in (agent.steps if agent else []) if s.tool_name]
            tokens = sum(s.input_tokens + s.output_tokens for s in (agent.steps if agent else []))
            checks = [r.status == lab["expected_status"], codes == want_codes]
            if inv_id == "gst_012":
                checks.append(r.suggested_po == lab["suggested_po"])
            ok &= all(checks)
            print(
                f"{inv_id} {'PASS' if all(checks) else 'FAIL'}  status={r.status} (want {lab['expected_status']}) "
                f"codes={codes}"
            )
            print(
                f"    agent tools: {tools or '-'} | suggested_po={r.suggested_po} "
                f"(want {lab.get('suggested_po', '-')}) | tokens={tokens} | notes={r.orchestration.notes if r.orchestration else '-'}"
            )
            if agent and agent.summary.summary:
                print(f"    summary: {agent.summary.summary[:200]}")
    shutil.rmtree(tmp, ignore_errors=True)
    if inconclusive:
        print("\nINCONCLUSIVE: the provider was unavailable for at least one call; rerun later.")
    return 0 if ok and not inconclusive else 1


if __name__ == "__main__":
    sys.exit(main())
