# MatchMind — Agentic Invoice Matching & GST Compliance

> An AI agent that reads supplier invoices, runs **3-way matching** (Invoice ↔ Purchase Order ↔ Goods Receipt), checks **Indian GST compliance**, flags fraud signals, and drafts the supplier follow-up — so Accounts Payable only touches the invoices that actually need a human.

![status](https://img.shields.io/badge/status-MVP-blue) ![python](https://img.shields.io/badge/python-3.11+-blue) ![license](https://img.shields.io/badge/license-MIT-green)

<!-- Replace with a real screenshot / GIF after the build -->
![demo](docs/assets/demo.gif)

---

## Why

In most enterprises, Accounts Payable (AP) clerks still match invoices against POs and receipts by hand. It is slow, error-prone, and the errors that slip through (overbilling, duplicate invoices, wrong GST) cost real money. Enterprise Source-to-Pay suites solve this with AI; MatchMind is a focused, open prototype of that workflow.

## What it does

| Capability | Description |
|---|---|
| **Invoice extraction** | LLM (text + vision fallback) turns a PDF/scan into validated structured JSON |
| **Agentic 3-way match** | A tool-calling agent decides which checks to run, looks up PO/GRN/vendor data, and explains its reasoning |
| **Deterministic rules engine** | Pass/fail decisions are made by auditable code, never by the LLM |
| **GST compliance (India)** | GSTIN checksum, state-code ↔ tax-type (CGST+SGST vs IGST), HSN format, tax arithmetic |
| **Fraud signals** | Duplicate invoices, bank-detail changes, vendor mismatch |
| **Human-in-the-loop** | Reviewer approves / rejects / holds each exception; every action is audit-logged |
| **Supplier email drafts** | One-click draft explaining the discrepancy to the vendor |
| **Ask your invoices** | Natural-language questions → safe, read-only SQL |
| **Evaluation harness** | Precision / recall against labelled planted errors |

## Results (fill after running `make eval`)

| Metric | Target | Actual |
|---|---|---|
| Field extraction accuracy | ≥ 90% | __ |
| Exception detection recall | ≥ 90% | __ |
| False-flag rate (clean invoices flagged) | ≤ 10% | __ |
| Straight-through (auto-matched) rate on clean set | ≥ 85% | __ |
| Median processing time / invoice | < 20 s | __ |

Evaluated on **__ real-world invoices** from the DocILE dataset + **__ Indian GST invoices**.

## Quickstart

```bash
git clone https://github.com/<you>/matchmind && cd matchmind
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env            # add GEMINI_API_KEY
make seed                       # builds SQLite DB: vendors, POs, GRNs + ground truth
make api                        # FastAPI on 127.0.0.1:8000 (docs at /docs)
make ui                         # Streamlit on 127.0.0.1:8501 (start the API first)
make eval                       # runs the evaluation harness, writes reports/eval.md
```

## Tech stack

Python 3.11 · FastAPI · Streamlit · SQLite (SQLAlchemy) · Pydantic v2 · Google Gemini (JSON-schema output + vision) · PyMuPDF / pdfplumber · pandas · sqlglot · pytest

## Documentation

| Doc | What's inside |
|---|---|
| [PRD](docs/PRD.md) | Problem, personas, user stories, acceptance criteria, success metrics |
| [TRD](docs/TRD.md) | Data models, DB schema, agent tools, matching & GST rules, API |
| [Architecture](docs/ARCHITECTURE.md) | Components, folder structure, key design decisions |
| [System Flow](docs/SYSTEM_FLOW.md) | Sequence diagrams and invoice state machine |
| [Security](docs/SECURITY.md) | Threat model incl. prompt injection, data handling |
| [UI/UX](docs/UI_UX.md) | Screens, components, states, microcopy |
| [Data](docs/DATA.md) | Datasets, PO/GRN generation, error-injection catalog |
| [Demo](docs/DEMO.md) | Ten-minute walkthrough: upload, review, hold, approve, reject |
| [Tasks](docs/TASKS.md) | Phased build plan |
| [CLAUDE.md](CLAUDE.md) | Instructions for AI coding assistants |

## Limitations

- POs and goods receipts are generated from real invoices (real enterprise PO data is confidential).
- DocILE invoices are mostly non-Indian; GST checks run only on invoices the agent identifies as Indian.
- Prototype: single tenant, no ERP integration, no SSO.

## Credits

Invoice documents from the [DocILE](https://github.com/rossumai/docile) benchmark (used under its dataset terms; raw data is **not** redistributed in this repo).

## License

MIT
