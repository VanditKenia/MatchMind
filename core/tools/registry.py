"""Dispatch for agent tool calls. Unknown tools and bad arguments return an error object to the
model; they never raise and never do anything."""

import re
from collections.abc import Callable
from typing import Any

from sqlalchemy import select

from core.agent.tool_schemas import SPECS
from core.db import models as m
from core.rules.gst import check_gst
from core.tools.context import ToolContext, jsonable
from core.tools.duplicates import check_duplicates
from core.tools.grn import get_goods_receipts
from core.tools.po import get_purchase_order, run_three_way_match, search_purchase_orders
from core.tools.vendor import get_vendor

NOTE_MAX = 500


def validate_gst(ctx: ToolContext, invoice_id: str) -> Any:
    ctx.own(invoice_id)
    return {"findings": jsonable(check_gst(ctx.invoice, ctx.cfg))}


def record_note(ctx: ToolContext, text: str) -> Any:
    """The only write: appends to this invoice's notes column. Nothing else is touched."""
    clean = re.sub(r"[\x00-\x1f]+", " ", text).strip()[:NOTE_MAX]
    if not clean:
        raise ValueError("note is empty")
    row = ctx.session.scalar(select(m.Invoice).where(m.Invoice.id == ctx.invoice_id))
    if row is None:
        raise ValueError("invoice row not found")
    row.notes = "\n".join(filter(None, [row.notes, f"[agent] {clean}"]))
    ctx.session.commit()
    return {"saved": True}


FUNCS: dict[str, Callable[..., Any]] = {
    "get_purchase_order": get_purchase_order,
    "search_purchase_orders": search_purchase_orders,
    "get_goods_receipts": get_goods_receipts,
    "get_vendor": get_vendor,
    "check_duplicates": check_duplicates,
    "validate_gst": validate_gst,
    "run_three_way_match": run_three_way_match,
    "record_note": record_note,
}


def execute(ctx: ToolContext, name: str, args: dict[str, Any]) -> dict[str, Any]:
    spec = SPECS.get(name)
    if spec is None:
        return {"error": f"unknown tool '{name}'"}
    props = spec.parameters["properties"]
    if extra := set(args) - set(props):
        return {"error": f"unexpected arguments: {sorted(extra)}"}
    if missing := [r for r in spec.parameters["required"] if r not in args]:
        return {"error": f"missing arguments: {missing}"}
    try:
        return {"result": jsonable(FUNCS[name](ctx, **args))}
    except (ValueError, TypeError, ArithmeticError) as exc:  # bad numbers/dates/ids from the model
        return {"error": str(exc)[:200]}
