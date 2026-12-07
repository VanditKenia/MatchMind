"""The only place invoice status is derived. Pure function of findings; no LLM input."""

from collections.abc import Iterable
from typing import Literal

from core.models import Decision, Finding

Status = Literal["AUTO_APPROVED", "EXCEPTION", "BLOCKED"]
_RANK = {"BLOCK": 0, "WARN": 1, "INFO": 2}


def decide(findings: Iterable[Finding]) -> Status:
    severities = {f.severity for f in findings}
    if "BLOCK" in severities:
        return "BLOCKED"
    if "WARN" in severities:
        return "EXCEPTION"
    return "AUTO_APPROVED"


def decide_all(findings: Iterable[Finding]) -> Decision:
    """Status plus every finding (each carries its reason code), most severe first."""
    fs = sorted(findings, key=lambda f: (_RANK[f.severity], f.code.value, f.line_no or 0))
    return Decision(status=decide(fs), findings=fs)
