"""Build data/matchmind.db, invoice PDFs and eval labels. Deterministic (seed 42)."""

import hashlib
import json
import random
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from core.config import settings
from core.db import models as m
from core.db.session import init_db
from core.decide import decide
from core.models import DEFAULT_SEVERITY, ExceptionCode, Finding
from core.money import q2
from scripts.inject_errors import grn_key, plant
from scripts.make_gst_invoices import CATALOGUE, DUPLICATES, generate

ROOT = Path(__file__).resolve().parent.parent
N_DISTRACTORS = 20


def _po_from_spec(spec: dict[str, Any], rng: random.Random, mult: int) -> dict[str, Any]:
    d = spec["invoice_date"]
    po_date = d - timedelta(days=rng.randint(20, 40))
    lines = [
        {
            **{k: ln[k] for k in ("description", "hsn_sac", "tax_rate_pct")},
            # realism noise: PO price within +-0.5% of invoice (inside tolerance)
            "unit_price": q2(ln["unit_price"] * (1 + Decimal(rng.randint(-50, 50)) / 10000)),
            "quantity": ln["quantity"] * mult,
        }
        for ln in spec["line_items"]
    ]
    return {
        "vendor_id": spec["vendor_id"],
        "po_date": po_date,
        "currency": "INR",
        "status": "OPEN",
        "lines": lines,
    }


def _grn(po: dict[str, Any], rng: random.Random) -> dict[str, Any]:
    return {
        "po_number": None,
        "received_date": po["po_date"] + timedelta(days=rng.randint(8, 18)),
        "lines": [ln["quantity"] for ln in po["lines"]],  # full PO quantity received
    }


def build_state(vendors: list[dict[str, Any]], specs: list[dict[str, Any]], rng: random.Random):
    state: dict[str, Any] = {"vendors": {v["id"]: dict(v) for v in vendors}, "pos": {}, "grns": {}}
    rebilled = {orig for orig, _ in DUPLICATES.values()}
    for spec in specs:
        if "dup_of" in spec:  # re-bills the original's PO
            continue
        po = _po_from_spec(spec, rng, 2 if spec["id"] in rebilled else 1)
        state["pos"][spec["po_number"]] = po
        grn = _grn(po, rng)
        grn["po_number"] = spec["po_number"]
        state["grns"][grn_key(spec)] = grn
    # distractor POs so search_purchase_orders has real work to do
    vids = list(state["vendors"])
    pool = [it for items in CATALOGUE.values() for it in items]
    for i in range(N_DISTRACTORS):
        items = rng.sample(pool, rng.randint(2, 3))
        po = {
            "vendor_id": rng.choice(vids),
            "po_date": date(2026, 8, 1) + timedelta(days=i * 3),
            "currency": "INR",
            "status": "OPEN",
            "lines": [
                {
                    "description": d,
                    "hsn_sac": h,
                    "tax_rate_pct": Decimal(18),
                    "unit_price": Decimal(rng.randint(lo, hi)),
                    "quantity": Decimal(rng.randint(5, 50)),
                }
                for d, h, _u, lo, hi in items
            ],
        }
        state["pos"][f"PO-2{i + 1:03d}"] = po
    return state


def _label(spec: dict[str, Any], truth: list[tuple[str, int | None]]) -> dict[str, Any]:
    codes = [ExceptionCode(c) for c, _ in truth]
    status = decide(Finding(code=c, severity=DEFAULT_SEVERITY[c], message="") for c in codes)
    fields = {
        k: spec[k]
        for k in (
            "invoice_number",
            "invoice_date",
            "vendor_name",
            "vendor_gstin",
            "po_number",
            "currency",
            "subtotal",
            "total",
            "line_items",
            "taxes",
            "vendor_address",
            "vendor_bank_account_last4",
            "buyer_gstin",
            "place_of_supply_state_code",
            "jurisdiction",
        )
    }
    label: dict[str, Any] = {
        "invoice_id": spec["id"],
        "file": spec["file"],
        "fields": fields,
        "expected_findings": [{"code": c, "line_no": n} for c, n in truth],
        "expected_status": status,
    }
    if "dup_of" in spec:
        label["duplicate_of"] = spec["dup_of"]  # process the original first
    if "PO_NOT_FOUND" in spec["errors"]:
        label["suggested_po"] = "PO-3" + spec["po_number"][3:]
    return label


def _json(o: Any) -> Any:
    if isinstance(o, (Decimal, date)):
        return str(o) if isinstance(o, Decimal) else o.isoformat()
    raise TypeError(type(o))


def build(db_url: str, invoice_dir: Path, labels_dir: Path) -> dict[str, Any]:
    rng = random.Random(42)
    vendors, specs = generate(invoice_dir, rng)
    state = build_state(vendors, specs, rng)
    truth = plant(state, specs, rng)

    labels = {s["id"]: _label(s, truth[s["id"]]) for s in specs}
    for fx, code, status in (
        ("fx_001", "LOW_EXTRACTION_CONFIDENCE", "EXCEPTION"),
        ("fx_002", "EXTRACTION_FAILED", "BLOCKED"),
    ):
        truth[fx] = [(code, None)]
        labels[fx] = {
            "invoice_id": fx,
            "file": f"{fx}.pdf",
            "fields": {},
            "expected_findings": [{"code": code, "line_no": None}],
            "expected_status": status,
        }
    labels_dir.mkdir(parents=True, exist_ok=True)
    for old in labels_dir.glob("*.json"):
        old.unlink()
    for lid, lab in labels.items():
        (labels_dir / f"{lid}.json").write_text(json.dumps(lab, indent=2, default=_json) + "\n")

    engine = create_engine(db_url)
    init_db(engine)
    with Session(engine) as s:
        s.add_all(
            m.Vendor(**{k: v for k, v in vd.items() if k != "address"})
            for vd in state["vendors"].values()
        )
        s.flush()
        for pn, po in state["pos"].items():
            s.add(
                m.PurchaseOrder(
                    po_number=pn,
                    vendor_id=po["vendor_id"],
                    po_date=po["po_date"],
                    currency=po["currency"],
                    status=po["status"],
                )
            )
        s.flush()
        for pn, po in state["pos"].items():
            s.add_all(
                m.PoLine(
                    po_number=pn,
                    line_no=i,
                    description=ln["description"],
                    hsn_sac=ln["hsn_sac"],
                    quantity=ln["quantity"],
                    unit_price=ln["unit_price"],
                    tax_rate_pct=ln["tax_rate_pct"],
                )
                for i, ln in enumerate(po["lines"], start=1)
            )
        for gn, g in state["grns"].items():
            s.add(
                m.GoodsReceipt(
                    grn_number=gn, po_number=g["po_number"], received_date=g["received_date"]
                )
            )
            s.flush()
            s.add_all(
                m.GrnLine(grn_number=gn, po_line_no=i, quantity_received=q)
                for i, q in enumerate(g["lines"], start=1)
            )
        s.add_all(
            m.GroundTruth(invoice_id=iid, expected_code=c, line_no=n)
            for iid, rows in truth.items()
            for c, n in rows
        )
        s.commit()
    return {
        "labels": labels,
        "sha": {
            i: hashlib.sha256((invoice_dir / l["file"]).read_bytes()).hexdigest()
            for i, l in labels.items()
        },
    }


def main() -> None:
    db_path = ROOT / settings.db_url.removeprefix("sqlite:///")
    db_path.parent.mkdir(parents=True, exist_ok=True)
    db_path.unlink(missing_ok=True)
    out = build(f"sqlite:///{db_path}", ROOT / "data/processed/invoices", ROOT / "eval/labels")
    n_err = sum(1 for l in out["labels"].values() if l["expected_findings"])
    print(f"seeded {db_path} | {len(out['labels'])} invoices, {n_err} with planted errors")


if __name__ == "__main__":
    main()
