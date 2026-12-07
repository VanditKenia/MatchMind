"""Live extraction eval: real Gemini calls on generated invoices only (free tier may train on inputs).

Scores extracted fields against eval/labels, then runs the two extraction fixtures end to end.
Prereq: `python -m scripts.build_seed` and GEMINI_API_KEY in .env.
"""

import json
import sys
import time
from collections import defaultdict
from decimal import Decimal
from pathlib import Path
from typing import Any

import pymupdf

from core.config import settings
from core.extract import ExtractionResult, extract_invoice
from core.llm import GeminiClient, LLMClient, LLMError, LLMResult
from core.models import ExtractedInvoice

ROOT = Path(__file__).resolve().parent.parent
INVOICES = ROOT / "data/processed/invoices"
SCORED = [f"gst_{i:03d}" for i in range(1, 11)]
TARGET = 0.85
MONEY_TOL = Decimal("0.01")

Tally = dict[str, list[int]]  # field -> [correct, total]


def _s(v: Any) -> str:
    return "" if v is None else str(v).strip()


def _money_eq(a: Any, b: Any) -> bool:
    try:
        return abs(Decimal(str(a)) - Decimal(str(b))) <= MONEY_TOL
    except Exception:  # noqa: BLE001 - unparsable value is simply a wrong answer
        return False


def score_fields(inv: ExtractedInvoice, label: dict[str, Any]) -> tuple[Tally, list[str]]:
    """Field-level accuracy: ids/text exact after trimming, money within 0.01, dates as ISO."""
    t: Tally = defaultdict(lambda: [0, 0])
    misses: list[str] = []

    def check(name: str, ok: bool, want: Any, got: Any) -> None:
        t[name][1] += 1
        t[name][0] += ok
        if not ok:
            misses.append(f"{name}: expected {want!r}, got {got!r}")

    d = inv.model_dump(mode="json")
    for f in (
        "invoice_number",
        "vendor_name",
        "vendor_gstin",
        "po_number",
        "currency",
        "buyer_gstin",
        "vendor_bank_account_last4",
        "place_of_supply_state_code",
        "jurisdiction",
    ):
        check(f, _s(d[f]) == _s(label[f]), label[f], d[f])
    check(
        "invoice_date",
        _s(d["invoice_date"]) == _s(label["invoice_date"]),
        label["invoice_date"],
        d["invoice_date"],
    )
    for f in ("subtotal", "total"):
        check(f, _money_eq(d[f], label[f]), label[f], d[f])

    want_lines, got_lines = label["line_items"], d["line_items"]
    check("line_count", len(want_lines) == len(got_lines), len(want_lines), len(got_lines))
    for i, w in enumerate(want_lines):
        g = got_lines[i] if i < len(got_lines) else {}
        check(
            "line.description",
            _s(g.get("description")).casefold() == _s(w["description"]).casefold(),
            w["description"],
            g.get("description"),
        )
        check(
            "line.hsn_sac", _s(g.get("hsn_sac")) == _s(w["hsn_sac"]), w["hsn_sac"], g.get("hsn_sac")
        )
        for f in ("quantity", "unit_price", "amount"):
            check(f"line.{f}", g.get(f) is not None and _money_eq(g[f], w[f]), w[f], g.get(f))

    got_tax = {x["type"]: x for x in d["taxes"]}
    check("tax_count", len(label["taxes"]) == len(d["taxes"]), len(label["taxes"]), len(d["taxes"]))
    for w in label["taxes"]:
        g = got_tax.get(w["type"])
        check("tax.amount", g is not None and _money_eq(g["amount"], w["amount"]), w, g)
    return t, misses


class CountingLLM:
    """Wraps the real client: counts calls and paces them for free-tier rate limits."""

    def __init__(self, inner: LLMClient, delay_s: float) -> None:
        self.inner, self.delay_s, self.calls = inner, delay_s, 0

    def extract_json(self, *args: Any, **kw: Any) -> LLMResult:
        if self.calls:
            time.sleep(self.delay_s)
        self.calls += 1
        return self.inner.extract_json(*args, **kw)


OUTAGE_RETRIES = 2
OUTAGE_PAUSE_S = 30.0
MIN_SCORED = 8  # of 11; fewer scored invoices means the run proves nothing


def extract_with_outage_retry(data: bytes, llm: LLMClient) -> ExtractionResult:
    """The client already retries 429/5xx; on a persistent outage pause longer and try again."""
    r = extract_invoice(data, llm)
    for _ in range(OUTAGE_RETRIES):
        if not r.llm_unavailable:
            break
        print(f"    provider unavailable; pausing {OUTAGE_PAUSE_S:.0f}s then retrying")
        time.sleep(OUTAGE_PAUSE_S)
        r = extract_invoice(data, llm)
    return r


def _summ(r: ExtractionResult) -> str:
    tok = sum(c.input_tokens + c.output_tokens for c in r.llm_calls)
    ms = sum(c.latency_ms for c in r.llm_calls)
    return f"{r.method or '-':6} calls={len(r.llm_calls)} tokens={tok} {ms}ms"


def main() -> int:
    if not settings.gemini_api_key:
        print("GEMINI_API_KEY is not set (add it to .env). Nothing was sent.")
        return 2
    if not (INVOICES / "gst_001.pdf").exists():
        print("Seed invoices missing: run `python -m scripts.build_seed` first.")
        return 2
    llm = CountingLLM(GeminiClient(), settings.eval_call_delay_s)
    labels = {p.stem: json.loads(p.read_text()) for p in (ROOT / "eval/labels").glob("*.json")}

    cases: list[tuple[str, bytes, dict[str, Any]]] = [
        (i, (INVOICES / f"{i}.pdf").read_bytes(), labels[i]["fields"]) for i in SCORED
    ]
    png = pymupdf.open(INVOICES / "gst_001.pdf")[0].get_pixmap(dpi=150).tobytes("png")
    cases.append(("gst_001.png", png, labels["gst_001"]["fields"]))  # exercises the vision path

    total: Tally = defaultdict(lambda: [0, 0])
    per_invoice: dict[str, Any] = {}
    all_ok = True
    unscored: list[str] = []
    for name, data, fields in cases:
        try:
            r = extract_with_outage_retry(data, llm)
        except LLMError as exc:
            print(f"{name:14} ERROR {exc}")
            all_ok = False
            continue
        if r.invoice is None and r.llm_unavailable:
            print(f"{name:14} UNSCORED (provider outage after retries)")
            unscored.append(name)
            per_invoice[name] = {"unscored": "provider outage"}
            continue
        if r.invoice is None:  # model answered but output never validated: a real failure
            print(f"{name:14} EXTRACTION_FAILED  {r.findings[0].message}")
            total["(extraction failed)"][1] += 15
            per_invoice[name] = {"failed": True}
            continue
        t, misses = score_fields(r.invoice, fields)
        c, n = sum(v[0] for v in t.values()), sum(v[1] for v in t.values())
        for k, (a, b) in t.items():
            total[k][0] += a
            total[k][1] += b
        flags = sorted({f.code.value for f in r.findings})
        print(f"{name:14} {c}/{n} fields  {_summ(r)}  flags={flags or '-'}")
        for m in misses:
            print(f"    miss {m}")
        per_invoice[name] = {
            "correct": c,
            "total": n,
            "flags": flags,
            "tokens": sum(x.input_tokens + x.output_tokens for x in r.llm_calls),
        }

    print(f"\n{'field':30}{'correct':>9}{'total':>7}{'acc':>7}")
    for k in sorted(total):
        a, b = total[k]
        print(f"{k:30}{a:>9}{b:>7}{(a / b if b else 0):>7.0%}")
    ca, cb = sum(v[0] for v in total.values()), sum(v[1] for v in total.values())
    acc = ca / cb if cb else 0.0
    scored = len(cases) - len(unscored)
    print(
        f"\nOVERALL field accuracy: {ca}/{cb} = {acc:.1%} (target {TARGET:.0%}) "
        f"on {scored} scored invoices incl. 1 PNG"
    )
    if unscored:
        print(f"UNSCORED, provider outage ({len(unscored)}): {', '.join(unscored)}")
    print()

    # extraction-stage fixtures, end to end
    r1 = extract_with_outage_retry((INVOICES / "fx_001.pdf").read_bytes(), llm)
    codes1 = sorted({f.code.value for f in r1.findings})
    ok1 = "LOW_EXTRACTION_CONFIDENCE" in codes1
    print(
        f"fx_001 (illegible fields)  expected LOW_EXTRACTION_CONFIDENCE  got {codes1}  "
        f"{'PASS' if ok1 else 'FAIL'}  {_summ(r1)}"
    )
    before = llm.calls
    r2 = extract_invoice((INVOICES / "fx_002.pdf").read_bytes(), llm)
    codes2 = sorted({f.code.value for f in r2.findings})
    ok2 = codes2 == ["EXTRACTION_FAILED"] and llm.calls == before
    print(
        f"fx_002 (corrupt PDF)       expected EXTRACTION_FAILED, no LLM call  got {codes2}, "
        f"calls={llm.calls - before}  {'PASS' if ok2 else 'FAIL'}"
    )

    (ROOT / "reports").mkdir(exist_ok=True)
    (ROOT / "reports/eval_extract.json").write_text(
        json.dumps(
            {
                "accuracy": acc,
                "target": TARGET,
                "fields": total,
                "invoices": per_invoice,
                "unscored": unscored,
                "fx_001": codes1,
                "fx_002": codes2,
                "model": settings.llm_model,
            },
            indent=2,
        )
    )
    enough = scored >= MIN_SCORED
    if not enough:
        print(f"Only {scored} invoices scored (need {MIN_SCORED}); rerun when the API is healthy.")
    return 0 if all_ok and enough and acc >= TARGET and ok1 and ok2 else 1


if __name__ == "__main__":
    sys.exit(main())
