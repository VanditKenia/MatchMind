"""Plant PO/GRN/vendor-master errors (DATA.md §3) and assemble ground truth.

The invoice PDFs are never touched here; invoice-level errors were planted by the generator.
"""

import random
from decimal import Decimal
from typing import Any

from core.money import q2

State = dict[str, Any]
Truth = dict[str, list[tuple[str, int | None]]]

# Codes that follow from a planted error even though nothing else was edited.
IMPLIED = {"GSTIN_INVALID": ["VENDOR_MISMATCH"]}  # printed GSTIN != GSTIN in vendor master
LINE_OF = {"PRICE_VARIANCE": 2, "QTY_EXCEEDS_RECEIPT": 1, "QTY_EXCEEDS_PO": 1, "HSN_INVALID": 1}


def plant(state: State, specs: list[dict[str, Any]], rng: random.Random) -> Truth:
    truth: Truth = {}
    for spec in specs:
        codes = list(spec["errors"])
        for c in spec["errors"]:
            codes += IMPLIED.get(c, [])
        if spec.get("dup_kind") == "near":
            codes.append("POSSIBLE_DUPLICATE")
        elif spec.get("dup_kind"):
            codes.append("DUPLICATE_INVOICE")
        truth[spec["id"]] = [(c, LINE_OF.get(c)) for c in codes]

        po = state["pos"].get(spec["po_number"])
        grn = state["grns"].get(grn_key(spec))
        inv_lines = spec["line_items"]
        for code in spec["errors"]:
            if code == "PRICE_VARIANCE":  # PO price 8-15% below invoice
                pct = Decimal(rng.randint(8, 15)) / 100
                po["lines"][1]["unit_price"] = q2(inv_lines[1]["unit_price"] * (1 - pct))
            elif code == "QTY_EXCEEDS_RECEIPT":
                grn["lines"][0] = (inv_lines[0]["quantity"] * Decimal("0.6")).to_integral_value(
                    "ROUND_FLOOR"
                )
            elif code == "QTY_EXCEEDS_PO":
                po["lines"][0]["quantity"] = (
                    inv_lines[0]["quantity"] * Decimal("0.7")
                ).to_integral_value("ROUND_FLOOR")
            elif code == "PO_NOT_FOUND":  # delete the PO, keep a similar one under another number
                state["pos"]["PO-3" + spec["po_number"][3:]] = {**po, "lines": po["lines"]}
                del state["pos"][spec["po_number"]]
                del state["grns"][grn_key(spec)]
            elif code == "VENDOR_MISMATCH":
                po["vendor_id"] = rng.choice([v for v in state["vendors"] if v != po["vendor_id"]])
            elif code == "BANK_DETAILS_CHANGED":
                v = state["vendors"][spec["vendor_id"]]
                v["bank_account_last4"] = f"{(int(v['bank_account_last4']) + 1111) % 10000:04d}"
            elif code == "PO_CLOSED":
                po["status"] = "CLOSED"
            elif code == "CURRENCY_MISMATCH":
                po["currency"] = "USD"
    return truth


def grn_key(spec: dict[str, Any]) -> str:
    return "GRN-" + spec["po_number"][3:]
