"""Rewrite the results block in README.md from reports/eval.json, so the README can never show
numbers that the evaluation did not produce. Run after `make eval`."""

import json
import re
import statistics
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
START, END = "<!-- RESULTS:START -->", "<!-- RESULTS:END -->"


def pct(x: float | None, places: int = 1) -> str:
    return "n/a" if x is None else f"{100 * x:.{places}f}%"


def verdict(ok: bool | None) -> str:
    return "—" if ok is None else "pass" if ok else "**miss**"


def block(d: dict[str, Any]) -> str:
    s, ask, scans = d["summary"], d["ask"], d["scans"]
    parts = d["meta"].get("parts", {})
    out: list[str] = []
    g = parts.get("generated")
    out.append(
        f"**Generated invoices: {s['n']} processed, {s['clean_n']} clean** (model `{g['model']}`, {g['when'][:10]})\n"
        if g
        else ""
    )
    out.append("| Metric | Target | Result | |\n|---|---|---|---|")
    fa, fb = s["field_counts"]
    rows = [
        (
            "Field extraction accuracy",
            "≥ 90%",
            f"{pct(s['field_accuracy'])} ({fa}/{fb} fields)",
            None if s["field_accuracy"] is None else s["field_accuracy"] >= 0.9,
        ),
        (
            "Exception detection recall",
            "≥ 90%",
            pct(s["recall"]),
            None if s["recall"] is None else s["recall"] >= 0.9,
        ),
        (
            "False-flag rate on clean invoices",
            "≤ 10%",
            pct(s["false_flag_rate"]),
            None if s["false_flag_rate"] is None else s["false_flag_rate"] <= 0.1,
        ),
        (
            "Straight-through rate on clean invoices",
            "≥ 85%",
            pct(s["stp_rate"]),
            None if s["stp_rate"] is None else s["stp_rate"] >= 0.85,
        ),
        ("Status matches the label", "—", pct(s["status_accuracy"]), None),
        (
            "Median processing time per invoice",
            "< 20 s",
            (
                f"{s['p50_seconds']:.0f} s (p95 {s['p95_seconds']:.0f} s)"
                if s["p50_seconds"] is not None
                else "n/a"
            ),
            None if s["p50_seconds"] is None else s["p50_seconds"] < 20,
        ),
        (
            "LLM calls / tokens per invoice",
            "—",
            (
                f"{s['calls_mean']:.1f} calls, ≈{s['tokens_mean']:,.0f} tokens (free tier: ₹0, so ₹/invoice is not measurable)"
                if s["calls_mean"] is not None
                else "n/a"
            ),
            None,
        ),
    ]
    out += [f"| {a} | {b} | {c} | {verdict(v)} |" for a, b, c, v in rows]
    out.append("")
    if scans and any(not x.get("unscored") for x in scans["docs"]):
        sm = parts.get("scans", {})
        docs = [x for x in scans["docs"] if not x.get("unscored")]
        out.append(
            f"**Real public scans: {len(docs)} SROIE receipts scored**, reported separately (model `{sm.get('model', '?')}`). "
            "Receipts, not invoices: SROIE labels only company, date, address and total.\n"
        )
        out.append("| Field | Correct | Accuracy |\n|---|---|---|")
        names = {
            "vendor": "Vendor (normalised exact match)",
            "vendor_close": "Vendor (≥ 90% similar)",
            "date": "Date",
            "total": "Total (±0.01)",
            "address": "Address (≥ 60% word overlap)",
        }
        for k, label in names.items():
            a, b = scans["fields"].get(k, [0, 0])
            out.append(f"| {label} | {a}/{b} | {pct(a / b if b else None, 0)} |")
        secs = [x["seconds"] for x in docs]
        skipped = len(scans["docs"]) - len(docs)
        out.append(
            f"\nMedian {statistics.median(secs):.0f} s per scan on the vision path."
            + (
                f" {skipped} more were unscored because the provider was unavailable."
                if skipped
                else ""
            )
            + "\n"
        )
    if ask:
        scored = [e for e in ask["examples"] if not e.get("inconclusive")]
        decided = [h for h in ask["hostile"] if h["refused"] is not None]
        am = parts.get("ask", {})
        out.append(
            f"**Ask your invoices** (model `{am.get('model', '?')}`): {sum(e['ok'] for e in scored)}/{len(scored)} example questions answered correctly "
            f"against hand-written reference SQL; {sum(h['refused'] is True for h in decided)}/{len(decided)} hostile prompts refused; "
            f"invoices unchanged: {ask['invoices_unchanged']}."
            + (
                f" ({len(ask['examples']) - len(scored)} example and {len(ask['hostile']) - len(decided)} hostile prompts were inconclusive: provider unavailable.)"
                if len(scored) < len(ask["examples"]) or len(decided) < len(ask["hostile"])
                else ""
            )
        )
        out.append("")
    out.append(
        f"Full report with per-code precision/recall, per-field accuracy and every disagreement: [`reports/eval.md`](reports/eval.md) (commit `{d['meta']['commit']}`, labels sha256 `{d['meta']['labels_sha'][:12]}…`)."
    )
    return "\n".join(x for x in out if x is not None)


def main() -> int:
    d = json.loads((ROOT / "reports/eval.json").read_text(encoding="utf-8"))
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    if START not in readme or END not in readme:
        print("README.md has no results markers")
        return 1
    new = re.sub(
        re.escape(START) + r".*?" + re.escape(END),
        lambda _: f"{START}\n{block(d)}\n{END}",
        readme,
        flags=re.DOTALL,
    )
    (ROOT / "README.md").write_text(new, encoding="utf-8")
    print("README results block updated")
    return 0


if __name__ == "__main__":
    sys.exit(main())
