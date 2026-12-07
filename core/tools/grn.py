from decimal import Decimal
from typing import Any

from core.db.repo import load_grns
from core.tools.context import ToolContext, jsonable


def get_goods_receipts(ctx: ToolContext, po_number: str) -> Any:
    grns = load_grns(ctx.session, po_number)
    received: dict[int, Decimal] = {}
    for g in grns:
        for line_no, qty in g.received.items():
            received[line_no] = received.get(line_no, Decimal(0)) + qty
    return {"grns": jsonable(grns), "received_total_by_po_line": jsonable(received)}
