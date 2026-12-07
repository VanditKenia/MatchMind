# System Flow — MatchMind

## 1. End-to-end processing

```mermaid
sequenceDiagram
    actor R as Reviewer
    participant UI as Streamlit
    participant API as FastAPI
    participant P as Pipeline
    participant X as Extractor
    participant L as Gemini
    participant A as Agent
    participant T as Tools/Rules
    participant DB as SQLite

    R->>UI: Upload invoice(s)
    UI->>API: POST /invoices
    API->>P: ingest (type check, SHA-256)
    P->>DB: insert invoice (RECEIVED)
    alt same file hash exists
        P->>DB: finding DUPLICATE_INVOICE → BLOCKED
    end
    P->>X: extract(file)
    X->>X: pdfplumber text
    alt text too short (scan)
        X->>X: render pages → PNG
    end
    X->>L: extraction prompt (+ images)
    L-->>X: JSON
    X->>X: Pydantic validate (repair once on error)
    X->>DB: extracted_json (EXTRACTED)
    P->>A: run_agent(invoice)
    loop ≤ 8 steps
        A->>L: messages + tool schemas
        L-->>A: tool_use
        A->>T: execute tool (read-only)
        T->>DB: query
        T-->>A: result
        A->>DB: agent_steps row
    end
    L-->>A: final JSON summary
    A->>T: backstop: run any skipped mandatory checks
    T-->>P: findings[]
    P->>P: decide(findings) → status
    P->>DB: findings + status + summary
    UI->>API: poll GET /invoices/{id}
    API-->>UI: status + findings
```

## 2. Agent decision logic (what the agent is expected to do)

```mermaid
flowchart TD
    S[Extracted invoice] --> V{Vendor in master?}
    V -- no --> VN[get_vendor by GSTIN / fuzzy name] --> V2{found?}
    V2 -- no --> F1[note: unknown vendor]
    V -- yes --> D[check_duplicates]
    V2 -- yes --> D
    F1 --> D
    D --> PO{PO number present & found?}
    PO -- yes --> G[get_goods_receipts] --> M[run_three_way_match]
    PO -- no --> SP[search_purchase_orders by vendor + amount] --> SG[suggest PO, do NOT link] --> M2[record PO_NOT_FOUND]
    M --> J{jurisdiction = IN?}
    M2 --> J
    J -- yes --> GST[validate_gst]
    J -- no --> SK[note: GST not applicable]
    GST --> E[Final summary + email_needed]
    SK --> E
```

## 3. Invoice state machine

```mermaid
stateDiagram-v2
    [*] --> RECEIVED
    RECEIVED --> EXTRACTED: extraction ok
    RECEIVED --> BLOCKED: extraction failed / file duplicate
    EXTRACTED --> AUTO_APPROVED: no WARN/BLOCK findings
    EXTRACTED --> EXCEPTION: ≥1 WARN
    EXTRACTED --> BLOCKED: ≥1 BLOCK
    EXCEPTION --> APPROVED: reviewer approve (comment)
    EXCEPTION --> REJECTED: reviewer reject (comment)
    EXCEPTION --> ON_HOLD: hold + email supplier
    ON_HOLD --> EXTRACTED: corrected invoice / reprocess
    BLOCKED --> APPROVED: override (reason ≥15 chars)
    BLOCKED --> REJECTED
    AUTO_APPROVED --> [*]
    APPROVED --> [*]
    REJECTED --> [*]
```

Every transition after `EXTRACTED` writes an `audit_log` row.

## 4. Human review flow

```mermaid
sequenceDiagram
    actor R as Reviewer
    participant UI
    participant API
    participant L as Gemini
    participant DB
    R->>UI: Open Queue (sorted: severity → amount → age)
    R->>UI: Open invoice
    UI->>API: GET /invoices/{id}
    API-->>UI: preview, fields, PO/GRN table, findings, agent trace
    opt Needs supplier follow-up
        R->>UI: Draft email
        UI->>API: POST /email-draft
        API->>L: email prompt (findings only)
        L-->>API: draft
        API-->>UI: editable draft
    end
    R->>UI: Approve / Reject / Hold + comment
    UI->>API: POST /actions
    API->>DB: status update + audit_log
```

## 5. Ask-your-invoices flow

```mermaid
flowchart LR
    Q[Question] --> P[Prompt with view schemas only] --> L[Gemini] --> SQL[SQL text]
    SQL --> G{sqlglot guard:<br/>single SELECT?<br/>allowlisted views?}
    G -- no --> X[Reject with message]
    G -- yes --> LIM[Force LIMIT 500] --> RO[(Read-only connection, 3 s timeout)] --> OUT[Table + chart]
```

## 6. Evaluation flow

```mermaid
flowchart LR
    RAW[DocILE subset + GST invoices] --> SEED[build_seed.py<br/>vendors/POs/GRNs]
    SEED --> INJ[inject_errors.py<br/>planted errors + ground_truth]
    INJ --> RUN[run pipeline on all]
    RUN --> CMP[compare findings vs ground truth<br/>fields vs labels]
    CMP --> REP[reports/eval.md]
```
