from decimal import Decimal

from core.agent.tool_schemas import MANDATORY, SPECS, TOOL_SPECS
from core.db.repo import load_priors
from core.models import ExtractedInvoice
from core.tools.context import ToolContext
from core.tools.registry import FUNCS, execute
from tests.integration.conftest import World


def ctx_for(world: World, inv_id: str = "gst_012") -> ToolContext:
    inv = ExtractedInvoice.model_validate(world.labels[inv_id]["fields"])
    return ToolContext(
        world.session, inv, "cur-1", None, load_priors(world.session, "cur-1"), world.cfg
    )


def test_exactly_the_eight_documented_tools_and_one_writer() -> None:
    assert [t.name for t in TOOL_SPECS] == [
        "get_purchase_order",
        "search_purchase_orders",
        "get_goods_receipts",
        "get_vendor",
        "check_duplicates",
        "validate_gst",
        "run_three_way_match",
        "record_note",
    ]
    assert set(FUNCS) == set(SPECS) and set(MANDATORY) <= set(SPECS)
    assert not any(
        n in SPECS for n in ("approve_invoice", "link_po", "update_vendor", "set_status")
    )


def test_bad_calls_return_errors_instead_of_raising_or_acting(world: World) -> None:
    c = ctx_for(world)
    assert "unknown tool" in execute(c, "approve_invoice", {})["error"]
    assert "unexpected" in execute(c, "get_vendor", {"name": "x", "status": "APPROVED"})["error"]
    assert "missing" in execute(c, "get_purchase_order", {})["error"]
    assert (
        "current invoice" in execute(c, "validate_gst", {"invoice_id": "someone-else"})["error"]
        or "invoice being" in execute(c, "validate_gst", {"invoice_id": "someone-else"})["error"]
    )
    assert "error" in execute(c, "search_purchase_orders", {"total_min": 10, "total_max": 5})
    assert "error" in execute(
        c,
        "check_duplicates",
        {"vendor_id": "V001", "invoice_number": "x", "total": 1, "invoice_date": "not-a-date"},
    )
    assert "error" in execute(c, "get_vendor", {})


def test_search_ranks_the_lookalike_po_first_and_caps_results(world: World) -> None:
    f = world.labels["gst_012"]["fields"]
    total = float(f["total"])
    c = ctx_for(world)
    out = execute(
        c,
        "search_purchase_orders",
        {"vendor_name": f["vendor_name"], "total_min": total * 0.95, "total_max": total * 1.05},
    )["result"]
    assert out[0]["po_number"] == world.labels["gst_012"]["suggested_po"]
    assert Decimal(out[0]["total"]) > 0 and len(out) <= 5
    wide = execute(c, "search_purchase_orders", {"total_min": 1, "total_max": 10**9})["result"]
    assert len(wide) == 5  # capped
