"""Reviewer actions and the invoice state machine (SYSTEM_FLOW §3). Pure code, no DB, no LLM.

EXCEPTION -> APPROVED | REJECTED | ON_HOLD
BLOCKED   -> REJECTED | ON_HOLD         (APPROVED only if ALLOW_BLOCKED_APPROVAL, with a reason)
ON_HOLD   -> REJECTED, or reprocess     (reject from hold is an addition, see DECISIONS.md)
AUTO_APPROVED / APPROVED / REJECTED / RECEIVED / EXTRACTED: no reviewer action
"""

from typing import Literal

from core.config import Settings, settings

Action = Literal["approve", "reject", "hold"]
TARGET: dict[Action, str] = {"approve": "APPROVED", "reject": "REJECTED", "hold": "ON_HOLD"}
ALLOWED: dict[str, set[Action]] = {
    "EXCEPTION": {"approve", "reject", "hold"},
    "BLOCKED": {"reject", "hold"},
    "ON_HOLD": {"reject"},
}
REPROCESSABLE = {"EXCEPTION", "BLOCKED", "ON_HOLD"}


class WorkflowError(Exception):
    http_status = 400


class IllegalTransition(WorkflowError):
    http_status = 409


class InvalidAction(WorkflowError):
    http_status = 422


def check_action(
    current: str, action: Action, comment: str | None, cfg: Settings = settings
) -> str:
    """Return the new status, or raise. State is checked first (409), then the comment (422)."""
    allowed = set(ALLOWED.get(current, set()))
    if current == "BLOCKED" and cfg.allow_blocked_approval:
        allowed.add("approve")
    if action not in allowed:
        if current == "BLOCKED" and action == "approve":
            raise IllegalTransition(
                "A BLOCKED invoice cannot be approved here. Reject it or put it on hold."
            )
        raise IllegalTransition(f"Cannot {action} an invoice that is {current}.")
    text = (comment or "").strip()
    if action in ("reject", "hold") and not text:
        raise InvalidAction(f"A comment is required to {action} an invoice.")
    if current == "BLOCKED" and action == "approve" and len(text) < cfg.override_min_chars:
        raise InvalidAction(
            f"Overriding a BLOCKED invoice needs a reason of at least {cfg.override_min_chars} characters."
        )
    return TARGET[action]


def check_reprocess(current: str) -> None:
    if current not in REPROCESSABLE:
        raise IllegalTransition(f"Cannot reprocess an invoice that is {current}.")
