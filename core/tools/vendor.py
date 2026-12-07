from typing import Any

from core.db.repo import lookup_vendor
from core.tools.context import ToolContext, jsonable


def get_vendor(ctx: ToolContext, name: str | None = None, gstin: str | None = None) -> Any:
    if not name and not gstin:
        raise ValueError("give a name or a gstin")
    v = lookup_vendor(ctx.session, name, gstin)
    return None if v is None else jsonable(v)  # bank: last 4 digits only, by construction
