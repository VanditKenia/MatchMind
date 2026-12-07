"""Tool declarations shown to the model (TRD §7). Every tool is read-only except record_note."""

from typing import Any

from core.llm import ToolSpec


def _obj(props: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {"type": "object", "properties": props, "required": required}


_S = {"type": "string"}
_N = {"type": "number"}

TOOL_SPECS: list[ToolSpec] = [
    ToolSpec(
        "get_purchase_order",
        "Fetch a purchase order (header, lines, computed total) by PO number, or null if none.",
        _obj({"po_number": _S}, ["po_number"]),
    ),
    ToolSpec(
        "search_purchase_orders",
        "Find up to 5 candidate POs by vendor and invoice-total range, with a similarity score. "
        "Use when the invoice has no PO number or the PO is not found. Candidates are only "
        "suggestions; nothing is linked.",
        _obj(
            {"vendor_name": _S, "vendor_gstin": _S, "total_min": _N, "total_max": _N},
            ["total_min", "total_max"],
        ),
    ),
    ToolSpec(
        "get_goods_receipts",
        "Fetch goods receipts for a PO and the total quantity received per PO line.",
        _obj({"po_number": _S}, ["po_number"]),
    ),
    ToolSpec(
        "get_vendor",
        "Look up the vendor master record by GSTIN or exact name, or null if unknown.",
        _obj({"name": _S, "gstin": _S}, []),
    ),
    ToolSpec(
        "check_duplicates",
        "Check whether this vendor already has an invoice with the same number, or the same "
        "total within the duplicate window.",
        _obj(
            {"vendor_id": _S, "invoice_number": _S, "total": _N, "invoice_date": _S},
            ["vendor_id", "invoice_number", "total", "invoice_date"],
        ),
    ),
    ToolSpec(
        "validate_gst",
        "Run the GST checks (GSTIN, tax type, tax amounts, HSN) on the current invoice.",
        _obj({"invoice_id": _S}, ["invoice_id"]),
    ),
    ToolSpec(
        "run_three_way_match",
        "Compare the current invoice against a PO and its goods receipts, line by line.",
        _obj({"invoice_id": _S, "po_number": _S}, ["invoice_id", "po_number"]),
    ),
    ToolSpec(
        "record_note",
        "Store a short explanation note on the current invoice. The only tool that writes.",
        _obj({"text": _S}, ["text"]),
    ),
]

SPECS = {t.name: t for t in TOOL_SPECS}
# Checks the pipeline guarantees regardless of what the agent calls (validate_gst only if IN).
MANDATORY = ("check_duplicates", "run_three_way_match", "validate_gst")
