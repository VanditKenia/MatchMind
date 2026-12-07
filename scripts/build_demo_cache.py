"""Build demo/cache/ from a real evaluation run, for the public demo's recorded-output fallback.

For each sample invoice that a real Gemini run processed, it records only what the *model* said:
the validated extraction JSON and the agent's sequence of tool calls plus its final explanation.
Tool results, rules, status and audit are NOT recorded: replay recomputes them live.

    python -m scripts.build_demo_cache [--db data/eval_run.sqlite]

The Ask recordings are the SQL a live model wrote for the example questions (guarded and executed
again on replay, exactly like live SQL). Synthetic data only; the files are committed.
"""

import argparse
import hashlib
import json
import sqlite3
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "demo/cache"
SAMPLES = ROOT / "data/processed/invoices"

# SQL written by a live gemini-3.5-flash model for these questions (recorded from real runs).
ASK_RECORDINGS = {
    "Vendors with most price variances": (
        "SELECT vendor_name, COUNT(*) AS variance_count FROM v_findings "
        "WHERE code = 'PRICE_VARIANCE' GROUP BY vendor_name ORDER BY variance_count DESC LIMIT 200"
    ),
    "Total value on hold": (
        "SELECT SUM(total) AS total_value_on_hold FROM v_invoices "
        "WHERE status = 'ON_HOLD' AND currency = 'INR' LIMIT 200"
    ),
    "Invoices blocked this week": (
        "SELECT id, invoice_number, vendor_name, total, currency, created_at FROM v_invoices "
        "WHERE status = 'BLOCKED' AND created_at >= DATE('now', '-7 days') "
        "ORDER BY created_at DESC LIMIT 200"
    ),
    "How many invoices are there in each status?": (
        "SELECT status, COUNT(*) AS invoice_count FROM v_invoices "
        "GROUP BY status ORDER BY invoice_count DESC LIMIT 200"
    ),
}


def turns_from_steps(steps: list[sqlite3.Row]) -> tuple[list[list[dict[str, Any]]], str]:
    """Rebuild the model's turns: a tool row with tokens starts a turn; zero-token rows that follow
    were requested in the same turn. The row without a tool name is the final answer."""
    turns: list[list[dict[str, Any]]] = []
    final = ""
    for s in steps:
        name = s["tool_name"]
        if name is None:
            final = s["reasoning"] or ""
        elif name.startswith(("llm:", "backstop:")):
            continue
        else:
            if (s["input_tokens"] or 0) > 0 or not turns:
                turns.append([])
            turns[-1].append({"name": name, "args": json.loads(s["tool_input"] or "{}")})
    return turns, final


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(ROOT / "data/eval_run.sqlite"))
    ap.add_argument(
        "--model", default=None, help="model name to record (default: from reports/eval.json)"
    )
    args = ap.parse_args()
    db = Path(args.db)
    if not db.exists():
        print(f"{db} not found: run `make eval` (generated part) first.")
        return 1
    model = args.model
    if model is None:
        meta = json.loads((ROOT / "reports/eval.json").read_text(encoding="utf-8"))["meta"]["parts"]
        model = meta["generated"]["model"]
    names_by_sha: dict[str, list[str]] = {}
    for p in sorted(SAMPLES.glob("*.pdf")):
        names_by_sha.setdefault(hashlib.sha256(p.read_bytes()).hexdigest(), []).append(p.name)

    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    OUT.mkdir(parents=True, exist_ok=True)
    for old in OUT.glob("*.json"):
        old.unlink()
    when = datetime.fromtimestamp(db.stat().st_mtime).strftime("%Y-%m-%d")
    written = 0
    for inv in conn.execute(
        "SELECT * FROM invoices WHERE file_sha256 IS NOT NULL AND extracted_json IS NOT NULL ORDER BY created_at"
    ):
        sha = inv["file_sha256"]
        if sha not in names_by_sha:
            continue
        steps = conn.execute(
            "SELECT * FROM agent_steps WHERE invoice_id = ? ORDER BY id", (inv["id"],)
        ).fetchall()
        turns, final = turns_from_steps(steps)
        status = conn.execute(
            "SELECT to_status FROM audit_log WHERE invoice_id = ? AND action = 'process'",
            (inv["id"],),
        ).fetchone()
        rec = {
            "sha256": sha,
            "samples": names_by_sha[sha],
            "model": model,
            "recorded": when,
            "recorded_status": (
                status["to_status"] if status else None
            ),  # for tests; replay recomputes it
            "extraction": json.loads(inv["extracted_json"]),
            "turns": turns,
            "final": final,
        }
        (OUT / f"{Path(names_by_sha[sha][0]).stem}.json").write_text(
            json.dumps(rec, indent=1), encoding="utf-8"
        )
        written += 1
    (OUT / "ask.json").write_text(json.dumps(ASK_RECORDINGS, indent=1), encoding="utf-8")
    print(
        f"wrote {written} invoice recordings + ask.json to {OUT.relative_to(ROOT)} (model {model}, recorded {when})"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
