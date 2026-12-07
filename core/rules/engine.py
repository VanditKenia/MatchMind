"""Single entry point. Mandatory checks always run; GST only for jurisdiction IN."""

from core.config import Settings, settings
from core.models import ExtractedInvoice, Finding, RuleContext
from core.rules.duplicates import check_duplicates
from core.rules.fraud import check_fraud
from core.rules.gst import check_gst
from core.rules.match import check_match


def run_all_rules(
    inv: ExtractedInvoice, ctx: RuleContext, cfg: Settings = settings
) -> list[Finding]:
    return [
        *check_match(inv, ctx, cfg),
        *check_duplicates(inv, ctx, cfg),
        *check_fraud(inv, ctx),
        *check_gst(inv, cfg),
    ]
