# MatchMind — Agentic Invoice Matching & GST Compliance

> An AI agent that reads supplier invoices, runs **3-way matching** (Invoice ↔ Purchase Order ↔ Goods Receipt), checks **Indian GST compliance**, flags fraud signals and drafts the supplier follow-up, so Accounts Payable only touches the invoices that actually need a human. **The LLM reads and explains; deterministic code decides.**

![status](https://img.shields.io/badge/status-prototype-blue) ![python](https://img.shields.io/badge/python-3.11+-blue) ![tests](https://img.shields.io/badge/tests-408%20passing-brightgreen) ![coverage](https://img.shields.io/badge/core%20coverage-98%25-brightgreen) ![license](https://img.shields.io/badge/license-MIT-green)

![Demo: upload, review, hold, blocked invoice, analytics, Ask](docs/assets/demo.gif)

*The demo path: upload → queue → review a price variance → hold and draft the supplier email → a blocked invoice → analytics → ask a question in plain English. Everything shown uses generated sample invoices.*

---

## The problem

In most enterprises, Accounts Payable clerks still match every supplier invoice against the **PO** (was this ordered, at this price?) and the **GRN** (did we actually receive it?) by hand, and check GST details (GSTIN, CGST/SGST vs IGST, HSN) to protect Input Tax Credit. It is slow and repetitive, and the errors that slip through (overbilling, duplicate invoices, changed bank details, wrong GST) cost real money. Most invoices are clean; clerks spend their day confirming that nothing is wrong.

**MatchMind** is a focused, open prototype of the workflow enterprise Source-to-Pay suites sell: clear the clean invoices automatically with an auditable reason, and put the rest in front of a person with the evidence, the expected-vs-actual numbers and a drafted email.

## The rule that matters: the LLM never decides status

Payment decisions have to be auditable and repeatable, so the model is kept out of them:

| The LLM does | Code does |
|---|---|
| Reads the document into a validated schema, with a confidence per field | Validates the schema and the arithmetic |
| Picks which lookups to run, explains what it found, and may *suggest* a PO | Runs **every mandatory check itself**, whatever the agent did or skipped |
| Words the greeting and sign-off of a supplier email | Writes the list of discrepancies from the rules' own messages |
| Turns a question into one SQL `SELECT` | Refuses anything that is not a single read-only query over three views |
| | **Derives the status** from the findings (`core/decide.py`, a pure function) |

How that is enforced, and tested (`tests/security/`): the agent's output type has **no status field**; `decide()` reads only finding severities; agent tools are read-only (the one write is a note); a suggested PO is verified against the database and never linked; invoice text reaches the model only inside `<invoice_document>` tags as user data; and a model that *obeys* an injected "approve this invoice" still cannot change the outcome.

## What it does

| Capability | How |
|---|---|
| **Extraction** | PDF text first, vision fallback for scans; schema-checked JSON with a one-shot repair; confidence per field; instruction-like text in a document raises a flag |
| **Agentic 3-way match** | A tool-calling agent looks up vendor, PO, goods receipts and duplicates, and explains; a backstop re-runs anything it skipped |
| **Rules engine** | Price (within 2% or ₹5), quantity vs GRN and vs cumulative PO, totals, currency, vendor and bank-detail changes, exact and near duplicates |
| **GST (India)** | GSTIN format and checksum, CGST+SGST vs IGST by place of supply, tax arithmetic, HSN format |
| **Review UI** | Queue by severity, original file beside findings, PO / GRN / invoice table with mismatches marked, reject / hold / approve with comments, BLOCKED invoices cannot be approved by default |
| **Audit** | Append-only log of every decision and reviewer action (who, what, when, from → to) |
| **Supplier email** | Drafted from the findings; never sent |
| **Ask your invoices** | Plain English → one guarded read-only SELECT on a read-only connection, with the SQL shown |
| **Evaluation** | `make eval`: accuracy, per-code precision/recall, latency, Ask accuracy, and real public scans reported separately |

## Architecture

<img src="docs/assets/architecture.png" alt="MatchMind architecture: amber components may call the LLM, green components are deterministic code that decides" width="520">

Layers and design decisions are in [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md), the data flow and state machine in [`docs/SYSTEM_FLOW.md`](docs/SYSTEM_FLOW.md), and every judgement call in [`docs/DECISIONS.md`](docs/DECISIONS.md).

## Results

Real Gemini calls (temperature 0) through `make eval`. Generated invoices and public scans are reported **separately**, and each part is stamped with the model that produced it.

<!-- RESULTS:START -->
**Generated invoices: 24 processed, 8 clean** (model `gemini-3.5-flash-lite`, 2026-12-07)

| Metric | Target | Result | |
|---|---|---|---|
| Field extraction accuracy | ≥ 90% | 99.6% (673/676 fields) | pass |
| Exception detection recall | ≥ 90% | 100.0% | pass |
| False-flag rate on clean invoices | ≤ 10% | 0.0% | pass |
| Straight-through rate on clean invoices | ≥ 85% | 100.0% | pass |
| Status matches the label | — | 100.0% | — |
| Median processing time per invoice | < 20 s | 42 s (p95 94 s) | **miss** |
| LLM calls / tokens per invoice | — | 4.1 calls, ≈10,206 tokens (free tier: ₹0, so ₹/invoice is not measurable) | — |

**Real public scans: 8 SROIE receipts scored**, reported separately (model `gemini-3.5-flash`). Receipts, not invoices: SROIE labels only company, date, address and total.

| Field | Correct | Accuracy |
|---|---|---|
| Vendor (normalised exact match) | 6/8 | 75% |
| Vendor (≥ 90% similar) | 7/8 | 88% |
| Date | 8/8 | 100% |
| Total (±0.01) | 8/8 | 100% |
| Address (≥ 60% word overlap) | 8/8 | 100% |

Median 15 s per scan on the vision path. 2 more were unscored because the provider was unavailable.

**Ask your invoices** (model `gemini-3.5-flash`): 1/1 example questions answered correctly against hand-written reference SQL; 2/2 hostile prompts refused; invoices unchanged: True. (2 example and 1 hostile prompts were inconclusive: provider unavailable.)

Full report with per-code precision/recall, per-field accuracy and every disagreement: [`reports/eval.md`](reports/eval.md) (commit `9e3a4dc`, labels sha256 `d7ec1e00f426…`).
<!-- RESULTS:END -->

**Read these honestly:**

- The generated invoices are machine-made PDFs with *planted* errors, so field accuracy on them is an upper bound; the clean set is only 8 invoices, so one false flag moves that rate by 12.5 points. Recall shows the rules and the data agree, not that real-world coverage is complete.
- **Processing time misses its target.** About four sequential model calls per invoice on a rate-limited free-tier model gives a median far above 20 s. Parallel tool calls, a faster model or skipping the agent for clean invoices are the obvious next steps; none is done.
- Cost is reported as tokens: the free tier is ₹0, and I did not invent paid-tier prices (set `LLM_PRICE_*` to get a ₹ figure).
- Three `QTY_EXCEEDS_PO` "false positives" in the per-code table all come from one fixture (`fx_001`, a degraded copy of an invoice that shares its PO). The rule is right that the same goods are billed twice; the label does not say so. Labels are generated once and never edited to improve a metric.
- The real scans are **receipts, not invoices**, and 10 is a small sample. The free tier's daily request quota cut the run short, so the Ask and scan parts ran on a different (larger) model than the generated part; the stamps above say which.

## Screenshots

| Review a price variance | Ask a question |
|---|---|
| ![Invoice detail](docs/assets/ui_07_invoice_exception.png) | ![Ask chart](docs/assets/ui_16_ask_chart.png) |

More in [`docs/assets/`](docs/assets/) and a ten-minute walkthrough in [`docs/DEMO.md`](docs/DEMO.md).

## Run it locally

Python 3.11+.

```bash
git clone https://github.com/VanditKenia/MatchMind && cd MatchMind
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
cp .env.example .env                                   # then put your key in GEMINI_API_KEY
make seed        # builds the SQLite DB: vendors, POs, GRNs, 23 labelled sample invoices (+ fetches 10 public scans)
make api         # FastAPI on 127.0.0.1:8000  (interactive docs at /docs)
make ui          # Streamlit on 127.0.0.1:8501 (start the API first)
```

A free Gemini API key works ([Google AI Studio](https://aistudio.google.com/)). **Free-tier inputs may be used by Google to improve its products, so only use the generated sample invoices (or other public documents).**

| Command | What it does |
|---|---|
| `make test` | The full test suite (no network: the LLM is always mocked) |
| `make cov` | Tests with coverage on `core/`, failing under 80% |
| `make lint` | `ruff`, `black --check`, `mypy --strict` on `core/` |
| `make eval` | The evaluation: live Gemini calls, about 15 to 30 minutes on the free tier → `reports/eval.md`. `--parts generated,ask,scans` re-runs one part |
| `make eval-rules` | Rules engine against the labels, no LLM (17/17 planted codes) |

No `make` (Windows)? Run the commands in the [`Makefile`](Makefile) directly, e.g. `python -m scripts.build_seed`, `python -m uvicorn app.main:app --host 127.0.0.1 --port 8000`, `python -m streamlit run ui/Home.py`.

## Tests and security

408 tests, **98% line coverage on `core/`** (target 80%). Beyond unit tests for every rule: the whole seeded set runs through the real pipeline with a scripted model and must reproduce every label; AppTest drives every Streamlit page; and `tests/security/` covers [`SECURITY.md`](docs/SECURITY.md) §7: injection fixtures and an obedient model, upload limits (renamed `.exe`, 11 MB, 100 pages, 51 files), the SQL guard through the API (`DROP`, `UPDATE`, `ATTACH`, multiple statements, forbidden tables), duplicates by hash and by vendor + number, and that the API key appears in no log, error, response or tracked file.

## Limitations

- **Prototype scope:** single tenant, no authentication (reviewer name is a header), SQLite, in-process background tasks, one buyer entity (Maharashtra). No ERP integration, no payment execution, no e-invoice/IRN checks. A server crash mid-processing leaves an invoice in `RECEIVED` until someone reprocesses it by hand.
- **Synthetic POs and GRNs:** real ones are confidential, so they are generated from the invoices. DocILE needs an access token I do not have, so no real invoices with PO data are used.
- **Rules are simple on purpose:** one tolerance rule (2% or ₹5), no line discounts, multi-rate GST by slab only, HSN checked for format only.
- **Prompt-injection detection** is an English phrase list over PDF text (not scans); the real defence is structural (the model cannot set status).
- **Ask** refuses what it cannot prove safe (a function allowlist), so some valid questions get "I can only answer read-only questions…"; numbers are shown raw, not in rupee grouping.
- **Latency misses its target:** the median is **41.6 s per invoice (p95 93.6 s) against the 20 s target** (see the results table). The cause is that each invoice takes about four sequential model calls (extraction, then the agent's tool turns and final answer), on a rate-limited free-tier model that I paced to stay under its per-minute limit. Batching tool calls and a paid tier would cut it; I have not measured either.
- **Public demo is capped:** it only processes the bundled synthetic samples, limits live model calls per hour and per visitor, and replays recorded model outputs when the live model is unavailable (rules, status and audit still run live). All visitors share one sandbox that resets on restart or on request.
- **Free-tier LLM:** rate and daily limits, and provider overloads (503) happen; the pipeline retries, then blocks the invoice with a clear reason instead of guessing.

## Documentation

| Doc | What's inside |
|---|---|
| [PRD](docs/PRD.md) | Problem, personas, user stories, acceptance criteria, success metrics |
| [TRD](docs/TRD.md) | Data models, DB schema, agent tools, matching and GST rules, API |
| [Architecture](docs/ARCHITECTURE.md) | Components, folder structure, key design decisions |
| [System Flow](docs/SYSTEM_FLOW.md) | Sequence diagrams and invoice state machine |
| [Security](docs/SECURITY.md) | Threat model including prompt injection, data handling |
| [UI/UX](docs/UI_UX.md) | Screens, states, microcopy, accessibility |
| [Data](docs/DATA.md) | Datasets, PO/GRN generation, error-injection catalogue |
| [Decisions](docs/DECISIONS.md) | Every judgement call and what was found by running it |
| [Demo](docs/DEMO.md) | Ten-minute walkthrough |
| [Tasks](docs/TASKS.md) | The phased build plan, ticked |
| [CLAUDE.md](CLAUDE.md) | Instructions for AI coding assistants |

## Live demo

**https://matchmind-su6g.onrender.com**: runs on Render's free tier (Docker: the API and the Streamlit UI in one container) in **demo mode**: synthetic sample invoices only, processing and Ask rate-capped, and a fallback that replays recorded model output when the daily Gemini quota is used up, so the demo always has something to show. The service sleeps when idle, so **the first load can take about a minute**. Steps: [`docs/DEPLOY.md`](docs/DEPLOY.md).

## Credits

- Real-scan evaluation uses 10 receipts from the public **ICDAR 2019 SROIE** dataset (Huang et al., *ICDAR2019 Competition on Scanned Receipt OCR and Information Extraction*), fetched at `make seed` time from a pinned commit of a public mirror and **not redistributed**. The original dataset's terms are research-oriented; check them before any other use.
- Invoices for the main evaluation are generated by [`scripts/make_gst_invoices.py`](scripts/make_gst_invoices.py) with fictitious vendors. [DocILE](https://github.com/rossumai/docile) was the planned source of real invoices but needs an access token.
- LLM: Google Gemini through the `google-genai` SDK, behind a small interface (`core/llm.py`) so the provider can be swapped.

## License

[MIT](LICENSE)
