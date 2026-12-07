from datetime import date
from decimal import Decimal
from typing import Any

from core.db import models as m
from core.models import RuleContext, VendorData
from core.rules.duplicates import check_duplicates as rule_check_duplicates
from core.tools.context import ToolContext, jsonable


def check_duplicates(
    ctx: ToolContext, vendor_id: str, invoice_number: str, total: float, invoice_date: str
) -> Any:
    row = ctx.session.get(m.Vendor, vendor_id)
    vendor = VendorData.model_validate(row, from_attributes=True) if row else None
    probe = ctx.invoice.model_copy(
        update={
            "invoice_number": invoice_number,
            "total": Decimal(str(total)),
            "invoice_date": date.fromisoformat(invoice_date),
        }
    )
    rc = RuleContext(vendor=vendor, priors=ctx.priors, file_sha256=ctx.file_sha256)
    return {
        "checked_against": len(ctx.priors),
        "findings": jsonable(rule_check_duplicates(probe, rc, ctx.cfg)),
    }
