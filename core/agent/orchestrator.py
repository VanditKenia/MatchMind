"""Tool-calling loop with a step cap, a trace, and a backstop.

The agent plans and explains; tools fetch; the rules decide. Whatever the agent does or skips,
the findings handed to decide.py come from `run_all_rules` below, so mandatory checks always
run and nothing the model says can add, remove or soften a finding.
"""

import json
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path

from core.agent.tool_schemas import MANDATORY, TOOL_SPECS
from core.config import Settings, settings
from core.db.repo import load_po
from core.extract import document_block
from core.llm import LLMClient, LLMError, ToolResult, Turn
from core.models import AgentStepRecord, AgentSummary, Finding
from core.rules.engine import run_all_rules
from core.tools.context import ToolContext
from core.tools.registry import execute

log = logging.getLogger(__name__)

PROMPT_PATH = Path(__file__).resolve().parent.parent.parent / "prompts" / "agent_system.md"
MAX_TOOL_OUTPUT_CHARS = 6000  # what the model sees; bounds token use
MAX_STORED_CHARS = 4000  # what the trace stores
UNAVAILABLE = "Agent summary unavailable."


@dataclass
class AgentRun:
    summary: AgentSummary
    steps: list[AgentStepRecord]
    called: set[str]  # tools that ran successfully
    step_limit_hit: bool = False
    failed: bool = False  # LLM unavailable


@dataclass
class Orchestration:
    findings: list[Finding]  # rule findings; always complete
    agent: AgentRun
    suggested_po: str | None  # verified against the DB, never linked
    notes: list[str] = field(default_factory=list)


def _load_prompt() -> str:
    return PROMPT_PATH.read_text(encoding="utf-8")


def _parse_final(text: str) -> AgentSummary:
    m = re.search(r"\{.*\}", text, re.DOTALL)
    try:
        if m is None:
            raise ValueError("no JSON object")
        s = AgentSummary.model_validate_json(m.group(0))  # unknown keys (e.g. status) ignored
    except ValueError:
        return AgentSummary(summary=UNAVAILABLE)
    return s.model_copy(
        update={"summary": s.summary[:1500], "reviewer_hint": (s.reviewer_hint or "")[:500] or None}
    )


def _clip(payload: str, n: int) -> str:
    return payload if len(payload) <= n else payload[:n] + "...[truncated]"


def run_agent(ctx: ToolContext, llm: LLMClient, cfg: Settings = settings) -> AgentRun:
    system = _load_prompt()
    doc = document_block(json.dumps(ctx.invoice.model_dump(mode="json")))
    turns = [Turn("user", f"Investigate this invoice. invoice_id: {ctx.invoice_id}\n\n{doc}")]
    steps: list[AgentStepRecord] = []
    called: set[str] = set()
    n = 0
    final_text: str | None = None

    for _ in range(cfg.llm_max_agent_steps):
        try:
            res = llm.generate_step(system, turns, TOOL_SPECS, cfg.llm_max_output_tokens)
        except LLMError as exc:
            log.warning("agent LLM call failed: %s", exc)
            steps.append(AgentStepRecord(step=n + 1, reasoning=f"agent stopped: {exc}"))
            return AgentRun(AgentSummary(summary=UNAVAILABLE), steps, called, failed=True)
        if not res.tool_calls:
            n += 1
            steps.append(
                AgentStepRecord(
                    step=n,
                    reasoning=_clip(res.text, MAX_STORED_CHARS),
                    latency_ms=res.latency_ms,
                    input_tokens=res.input_tokens,
                    output_tokens=res.output_tokens,
                )
            )
            final_text = res.text
            break
        turns.append(Turn("model", res.text, res.tool_calls, raw=res.raw))
        results: list[ToolResult] = []
        for i, call in enumerate(res.tool_calls):
            out = execute(ctx, call.name, call.args)
            if "error" not in out:
                called.add(call.name)
            payload = json.dumps(out, default=str)
            n += 1
            steps.append(
                AgentStepRecord(
                    step=n,
                    tool_name=call.name,
                    tool_input=_clip(json.dumps(call.args), 1000),
                    tool_output=_clip(payload, MAX_STORED_CHARS),
                    reasoning=_clip(res.text, MAX_STORED_CHARS) if i == 0 and res.text else None,
                    latency_ms=res.latency_ms if i == 0 else 0,
                    input_tokens=res.input_tokens if i == 0 else 0,
                    output_tokens=res.output_tokens if i == 0 else 0,
                )
            )
            shown = (
                out
                if len(payload) <= MAX_TOOL_OUTPUT_CHARS
                else {"truncated": payload[:MAX_TOOL_OUTPUT_CHARS]}
            )
            results.append(ToolResult(call.name, shown))
        turns.append(Turn("tool", tool_results=results))

    step_limit_hit = final_text is None
    if final_text is None:
        # Out of turns: one last call with no tools, so the work already done still gets explained.
        turns[-1].text = (
            "You have used all your tool steps. Do not call any tool. Reply now with the final "
            "JSON only, based on what you have gathered."
        )
        try:
            res = llm.generate_step(system, turns, [], cfg.llm_max_output_tokens)
        except LLMError as exc:
            log.warning("agent final call failed: %s", exc)
            return AgentRun(AgentSummary(summary=UNAVAILABLE), steps, called, step_limit_hit=True)
        steps.append(
            AgentStepRecord(
                step=n + 1,
                reasoning=_clip(res.text, MAX_STORED_CHARS),
                latency_ms=res.latency_ms,
                input_tokens=res.input_tokens,
                output_tokens=res.output_tokens,
            )
        )
        final_text = res.text if not res.tool_calls else None
    if final_text is None:
        return AgentRun(AgentSummary(summary=UNAVAILABLE), steps, called, step_limit_hit=True)
    return AgentRun(_parse_final(final_text), steps, called, step_limit_hit=step_limit_hit)


def verify_suggested_po(ctx: ToolContext, po_number: str | None) -> str | None:
    """A suggestion survives only if it exists, belongs to this vendor, and the invoice's own
    PO is missing. The agent's claim is never trusted or linked."""
    if not po_number:
        return None
    rc = ctx.rule_context()
    if rc.po is not None:
        return None
    po = load_po(ctx.session, po_number.strip())
    if po is None or (rc.vendor is not None and po.vendor_id != rc.vendor.id):
        return None
    return po.po_number


def orchestrate(ctx: ToolContext, llm: LLMClient, cfg: Settings = settings) -> Orchestration:
    run = run_agent(ctx, llm, cfg)
    findings = run_all_rules(ctx.invoice, ctx.rule_context(), cfg)  # the backstop

    required = [t for t in MANDATORY if t != "validate_gst" or ctx.invoice.jurisdiction == "IN"]
    skipped = [t for t in required if t not in run.called]
    steps = list(run.steps)
    for name in skipped:
        steps.append(
            AgentStepRecord(
                step=len(steps) + 1,
                tool_name=f"backstop:{name}",
                tool_output="not completed by the agent; run by the orchestrator",
            )
        )
    run.steps = steps

    notes = []
    if run.failed:
        notes.append("agent unavailable: result is rules-only")
    if run.step_limit_hit:
        notes.append("agent step limit reached")
    if skipped and not run.failed:
        notes.append(f"backstop ran: {', '.join(skipped)}")
    return Orchestration(
        findings=findings,
        agent=run,
        suggested_po=verify_suggested_po(ctx, run.summary.suggested_po),
        notes=notes,
    )
