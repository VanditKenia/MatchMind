# Build Plan — MatchMind

Work top to bottom. Each phase ends with its **Done when** check passing. Commit after every phase.

## Phase 0 — Scaffold
- [x] Folder structure per ARCHITECTURE.md, `requirements.txt`, `Makefile`, `.env.example`, `.gitignore` (`data/`, `.env`, `.venv`)
- [x] `core/config.py` (pydantic-settings), `core/models.py` (TRD §3), `core/db/schema.sql` + SQLAlchemy models
- [x] ruff + black + pytest configured
**Done when:** `make test` runs (0 tests OK) and `python -c "import core"` works.

## Phase 1 — Data
- [x] `scripts/fetch_docile.py` (no token: reports fallback; real-invoice parsing not built)
- [x] `scripts/make_gst_invoices.py` (15–20 Indian GST PDFs)
- [x] `scripts/build_seed.py`, `scripts/inject_errors.py` (DATA.md)
- [x] `make seed`
**Done when:** DB has vendors, POs, GRNs; `ground_truth` covers every exception code ≥ 1×.

## Phase 2 — Rules engine (no LLM)
- [x] `rules/gst.py` (checksum, tax type, tax amount, HSN) + unit tests
- [x] `rules/match.py` (price, qty vs GRN, qty vs PO, totals, currency) + tests
- [x] `rules/duplicates.py`, `rules/fraud.py` + tests
- [x] `core/decide.py`
**Done when:** running rules on ground-truth *annotations* (not LLM output) gives 100% recall — proves rules are correct before the LLM is involved.

## Phase 3 — Extraction
- [x] `core/ingest.py` (magic bytes, size/page caps, SHA-256)
- [x] `core/extract.py` + `prompts/extract.md` (text → vision fallback, repair retry, confidences)
- [x] `core/validate.py` (arithmetic sanity)
**Done when:** field accuracy ≥ 85% on 10 invoices.

## Phase 4 — Agent
- [x] `agent/tool_schemas.py`, `tools/*`
- [x] `agent/orchestrator.py` with step cap, trace logging, mandatory-check backstop
- [x] `prompts/agent_system.md`
- [x] `core/pipeline.py`
**Done when:** a missing-PO invoice gets a correct *suggested* PO, and the injection fixture cannot change status.

## Phase 5 — API
- [x] Endpoints per TRD §8, background processing, audit log on actions
- [x] Email draft endpoint + `prompts/email.md`
**Done when:** `/docs` works and an upload→process→approve round-trip passes an integration test.

## Phase 6 — UI
- [ ] Pages per UI_UX.md: Home, Upload, Queue, Invoice Detail, Analytics
- [ ] Override modal for BLOCKED, highlighted mismatch cells
**Done when:** full demo path works end to end in the browser.

## Phase 7 — Ask (P2, skip if short on time)
- [ ] `core/ask.py` with sqlglot guard, read-only connection, `prompts/ask.md`, Ask page
- [ ] security tests for SQL guard

## Phase 8 — Eval & polish
- [ ] `eval/run_eval.py` → `reports/eval.md`
- [ ] Fill README results table, add screenshot/GIF, architecture image
- [ ] Security tests (SECURITY.md §7)
- [ ] Deploy UI (Streamlit Community Cloud) on synthetic GST data only
- [ ] **TODO:** evaluate extraction on 10 real public scans (e.g. SROIE or DocILE), because the generated PDFs are too easy (100% on clean machine-made text). Report accuracy separately from the generated set. Keep the free-tier rule in mind: public, licence-permitting documents only.
**Done when:** README shows real numbers and a live demo link.
