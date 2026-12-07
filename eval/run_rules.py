"""Run the deterministic rules over every seed label (annotations, not LLM output).

Prints per-code precision/recall and exits non-zero if any planted flag is missed.
Prereq: `python -m scripts.build_seed`.
"""

import hashlib
import json
import sys
from collections import Counter
from pathlib import Path

from sqlalchemy.orm import Session

from core.config import settings
from core.db.repo import load_context, to_prior
from core.db.session import get_engine
from core.decide import decide, decide_all
from core.models import DEFAULT_SEVERITY, ExceptionCode, ExtractedInvoice, Finding, PriorInvoice
from core.rules.engine import run_all_rules

ROOT = Path(__file__).resolve().parent.parent
Key = tuple[str, int | None]
# Raised from the document itself (extraction stage), so annotations cannot reproduce them.
EXTRACTION_STAGE = {"LOW_EXTRACTION_CONFIDENCE", "EXTRACTION_FAILED", "PROMPT_INJECTION_SUSPECTED"}


def main() -> int:
    labels = [json.loads(p.read_text()) for p in sorted((ROOT / "eval/labels").glob("*.json"))]
    tp: Counter[str] = Counter()
    fp: Counter[str] = Counter()
    fn: Counter[str] = Counter()
    misses: list[str] = []
    status_ok = clean = clean_flagged = tested = 0
    skipped: list[str] = []
    priors: list[PriorInvoice] = []
    with Session(get_engine()) as s:
        for lab in labels:  # id order: originals before their duplicates
            expected: set[Key] = {
                (f["code"], f["line_no"])
                for f in lab["expected_findings"]
                if f["code"] not in EXTRACTION_STAGE
            }
            if not lab["fields"]:  # extraction-stage fixtures; Phase 3
                skipped.append(lab["invoice_id"])
                continue
            tested += 1
            inv = ExtractedInvoice.model_validate(lab["fields"])
            sha = hashlib.sha256((ROOT / "data/processed/invoices" / lab["file"]).read_bytes())
            ctx = load_context(s, inv, sha.hexdigest(), priors)
            decision = decide_all(run_all_rules(inv, ctx))
            actual: set[Key] = {(f.code.value, f.line_no) for f in decision.findings}
            for code, line in expected & actual:
                tp[code] += 1
            for code, line in expected - actual:
                fn[code] += 1
                misses.append(f"{lab['invoice_id']}: missed {code} line={line}")
            for code, line in actual - expected:
                fp[code] += 1
                misses.append(f"{lab['invoice_id']}: unexpected {code} line={line}")
            want = decide(
                Finding(
                    code=ExceptionCode(c), severity=DEFAULT_SEVERITY[ExceptionCode(c)], message=""
                )
                for c, _ in expected
            )
            status_ok += decision.status == want
            if not expected:
                clean += 1
                clean_flagged += bool({c for c, _ in actual} - {"HSN_INVALID"})
            priors.append(to_prior(inv, lab["invoice_id"], ctx, decision.status))
    codes = [c.value for c in ExceptionCode if tp[c.value] + fn[c.value] + fp[c.value]]
    print(f"{'code':28}{'TP':>4}{'FP':>4}{'FN':>4}{'prec':>8}{'recall':>8}")
    for c in codes:
        p = tp[c] / (tp[c] + fp[c]) if tp[c] + fp[c] else 1.0
        r = tp[c] / (tp[c] + fn[c]) if tp[c] + fn[c] else 1.0
        print(f"{c:28}{tp[c]:>4}{fp[c]:>4}{fn[c]:>4}{p:>8.0%}{r:>8.0%}")
    print(
        f"\nrecall {sum(tp.values())}/{sum(tp.values()) + sum(fn.values())} | "
        f"status match {status_ok}/{tested} | clean flagged {clean_flagged}/{clean} | "
        f"skipped (Phase 3): {', '.join(skipped)} | tol {settings.price_tolerance_pct}% / "
        f"{settings.price_tolerance_abs}"
    )
    for m in misses:
        print("  !", m)
    return 1 if fn or fp else 0


if __name__ == "__main__":
    sys.exit(main())
