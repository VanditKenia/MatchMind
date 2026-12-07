# Architecture — MatchMind

## 1. High-level components

```mermaid
flowchart LR
    U[AP Reviewer] -->|browser| UI[Streamlit UI]
    UI -->|REST| API[FastAPI]
    API --> ING[Ingestion]
    ING --> EXT[Extractor<br/>text → vision fallback]
    EXT --> LLM[(Gemini API)]
    EXT --> VAL[Schema & arithmetic validator]
    VAL --> AG[Agent Orchestrator]
    AG <-->|tool calls| LLM
    AG --> TOOLS[Tool layer<br/>read-only]
    TOOLS --> DB[(SQLite)]
    AG --> RULES[Rules Engine<br/>3-way match · GST · duplicates]
    RULES --> DEC[Status Decider]
    DEC --> DB
    API --> ASK[NL→SQL Guard]
    ASK --> RO[(SQLite read-only)]
    API --> AUD[Audit Log]
    AUD --> DB
    EVAL[Eval Harness] --> API
```

## 2. Layers & responsibilities

| Layer | Module | Responsibility | Talks to LLM? |
|---|---|---|---|
| Presentation | `ui/` | Queue, detail, review, analytics, ask | No |
| API | `app/api/` | HTTP, auth stub, validation, background jobs | No |
| Ingestion | `core/ingest.py` | File type check, SHA-256, page render | No |
| Extraction | `core/extract.py` | Prompting, JSON repair, confidence | **Yes** |
| Validation | `core/validate.py` | Pydantic + arithmetic sanity | No |
| Agent | `core/agent/` | Plan checks, call tools, explain | **Yes** |
| Tools | `core/tools/` | DB lookups, wrappers over rules | No |
| Rules | `core/rules/` | Match, GST, duplicate, fraud rules | No |
| Decision | `core/decide.py` | Findings → status | No |
| Ask | `core/ask.py` | NL→SQL, sqlglot guard | **Yes** |
| Persistence | `core/db/` | SQLAlchemy models, repos | No |

## 3. Folder structure

```
matchmind/
├── CLAUDE.md
├── README.md
├── Makefile
├── requirements.txt
├── .env.example
├── app/
│   ├── main.py                 # FastAPI app
│   └── api/
│       ├── invoices.py
│       ├── ask.py
│       └── metrics.py
├── core/
│   ├── config.py
│   ├── models.py               # Pydantic schemas
│   ├── ingest.py
│   ├── extract.py
│   ├── validate.py
│   ├── decide.py
│   ├── pipeline.py             # ingest → extract → agent → decide
│   ├── agent/
│   │   ├── orchestrator.py
│   │   └── tool_schemas.py
│   ├── tools/
│   │   ├── po.py  grn.py  vendor.py  duplicates.py
│   ├── rules/
│   │   ├── match.py  gst.py  duplicates.py  fraud.py
│   ├── ask.py
│   └── db/
│       ├── schema.sql  models.py  repo.py  session.py
├── prompts/
│   ├── extract.md  agent_system.md  email.md  ask.md
├── ui/
│   ├── Home.py
│   └── pages/
│       ├── 1_Upload.py  2_Queue.py  3_Invoice.py  4_Analytics.py  5_Ask.py
├── scripts/
│   ├── fetch_docile.py         # downloads subset (needs access token)
│   ├── build_seed.py           # vendors, POs, GRNs from invoices
│   ├── inject_errors.py        # planted errors + ground truth
│   └── make_gst_invoices.py    # Indian GST invoice PDFs
├── eval/
│   ├── run_eval.py
│   └── labels/
├── data/                       # gitignored: raw/, processed/, matchmind.db
├── reports/
├── tests/
│   ├── unit/  integration/  fixtures/
└── docs/
```

## 4. Key design decisions

**ADR-1: LLM explains, code decides.**
Payment decisions must be auditable and repeatable. The LLM extracts data and orchestrates/explains; the final status is a pure function of rule findings. This removes the "LLM approved a fraudulent invoice" failure mode and makes the eval meaningful.

**ADR-2: Agent with mandatory-check backstop.**
A tool-calling agent adds flexibility (e.g., searching for a missing PO, deciding GST applies) but the orchestrator re-runs mandatory checks if the agent skipped them. We get adaptability without losing coverage.

**ADR-3: Text first, vision fallback.**
pdfplumber text is cheap and accurate for digital PDFs; scans (< 50 chars of text per page) are rendered with PyMuPDF and sent to the vision model.

**ADR-4: SQLite + SQLAlchemy.**
Zero setup for reviewers cloning the repo; the ORM keeps a Postgres migration trivial.

**ADR-5: Decimal everywhere for money.**
Float rounding would create false `TOTAL_MISMATCH` findings.

**ADR-6: Jurisdiction routing.**
Extraction outputs `jurisdiction`; GST rules run only for `IN`. Keeps real non-Indian DocILE invoices usable without false GST flags.

## 5. Scaling path (beyond MVP)

| Now | Later |
|---|---|
| BackgroundTasks | Celery/RQ + Redis queue |
| SQLite | Postgres, row-level tenant isolation |
| Polling | WebSocket/SSE status |
| Local files | S3-compatible object storage, signed URLs |
| Single model | Cheap model for extraction, stronger model for agent; caching by file hash |
| Synthetic PO/GRN | ERP connectors (SAP OData, Oracle REST) |
