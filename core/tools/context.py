"""Per-invoice state the agent's tools read from. Tools never receive a free-form invoice id."""

import json
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel
from sqlalchemy.orm import Session

from core.config import Settings, settings
from core.db.repo import load_context
from core.models import ExtractedInvoice, PriorInvoice, RuleContext


@dataclass
class ToolContext:
    session: Session
    invoice: ExtractedInvoice
    invoice_id: str
    file_sha256: str | None
    priors: list[PriorInvoice]
    cfg: Settings = field(default_factory=lambda: settings)
    _rule_ctx: RuleContext | None = None

    def rule_context(self) -> RuleContext:
        if self._rule_ctx is None:
            self._rule_ctx = load_context(self.session, self.invoice, self.file_sha256, self.priors)
        return self._rule_ctx

    def own(self, invoice_id: str) -> None:
        if invoice_id != self.invoice_id:
            raise ValueError("invoice_id must be the invoice being processed")


def jsonable(value: Any) -> Any:
    """Pydantic models / lists of models -> plain JSON data."""
    if isinstance(value, BaseModel):
        return json.loads(value.model_dump_json())
    if isinstance(value, list):
        return [jsonable(v) for v in value]
    if isinstance(value, dict):
        return {str(k): jsonable(v) for k, v in value.items()}
    return json.loads(json.dumps(value, default=str))
