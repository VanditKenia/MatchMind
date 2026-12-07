# PRD — MatchMind: Agentic Invoice Matching & GST Compliance

| | |
|---|---|
| **Author** | Vandit Kenia |
| **Status** | MVP — v1.0 |
| **Last updated** | 01 Dec 2026 |

---

## 1. Problem statement

In the Procure-to-Pay cycle, every supplier invoice must be checked against the **Purchase Order (PO)** (was this ordered, at this price?) and the **Goods Receipt Note (GRN)** (did we actually receive it?) before payment. This is **3-way matching**.

Today, AP clerks in mid-to-large Indian enterprises:
- open the invoice PDF, find the PO in the ERP, find the GRN, and compare line by line;
- manually validate GST details (GSTIN, CGST/SGST vs IGST, HSN codes) to protect Input Tax Credit;
- catch duplicates and changed bank details only by memory or luck.

**Result:** slow cycle times, late-payment penalties, overpayments, lost GST credit, and fraud exposure. Most invoices are actually clean — clerks spend the majority of their time confirming that nothing is wrong.

> **How might we** let AP teams spend their time only on invoices that genuinely need human judgement — while making every automated decision explainable and auditable?

## 2. Goals & non-goals

**Goals (v1)**
1. Auto-clear clean invoices (straight-through processing) with an auditable reason trail.
2. Detect and explain the common exception types (price, quantity, missing PO, duplicate, GST, fraud signals).
3. Give reviewers a fast exception queue with one-click actions and a drafted supplier email.
4. Measure quality with a reproducible evaluation harness.

**Non-goals (v1)**
- Actual payment execution or ERP write-back (SAP/Oracle integration).
- Multi-tenant SaaS, SSO, role hierarchies beyond reviewer/viewer.
- 2-way matching for services invoices, non-PO invoices workflow.
- Training a custom extraction model.

## 3. Personas

| Persona | Role | Needs | Pain today |
|---|---|---|---|
| **Priya — AP Executive** (primary) | Processes 80–150 invoices/day | Know instantly which invoices need attention and why | Opens 3 systems per invoice; repetitive checks |
| **Rahul — AP Manager** | Owns cycle time & accuracy | Queue health, exception trends, audit trail | No visibility until month-end close |
| **Meera — Finance Controller / CFO office** | Compliance & leakage | GST credit protection, fraud prevention, metrics | Discovers leakage in audits, too late |

## 4. User journeys

**J1 — Clean invoice (happy path):** Invoice arrives → extracted → agent finds PO & GRN → all rules pass → status `AUTO_APPROVED` with a reason trail. Priya never touches it.

**J2 — Price variance:** Invoice unit price is 8% above PO → `EXCEPTION` → appears top of Priya's queue with "Unit price ₹1,080 vs PO ₹1,000 (+8%, tolerance 2%)" → Priya clicks *Draft email* → edits → *Hold & email supplier*.

**J3 — Duplicate invoice:** Same vendor + invoice number (or same amount within 7 days) already paid → `BLOCKED` → red banner, approval disabled without override reason.

**J4 — GST mismatch:** Vendor in Maharashtra (27), buyer in Karnataka (29) but invoice charges CGST+SGST → `EXCEPTION` with "Inter-state supply should be IGST" → protects ITC.

**J5 — Manager insight:** Rahul asks "Which vendors had the most price variances this month?" → table + chart.

## 5. Features & priority

| ID | Feature | Priority |
|---|---|---|
| F1 | Upload PDF/image invoices (single & batch) | P0 |
| F2 | LLM extraction to validated schema with per-field confidence | P0 |
| F3 | Agentic orchestration with tools (PO, GRN, vendor, duplicate, GST lookups) | P0 |
| F4 | Deterministic 3-way match rules with configurable tolerances | P0 |
| F5 | GST compliance checks (India) | P0 |
| F6 | Exception queue + invoice detail view with evidence | P0 |
| F7 | Approve / Reject / Hold with mandatory comment on override; audit log | P0 |
| F8 | Supplier email draft | P1 |
| F9 | Evaluation harness + report | P0 |
| F10 | Analytics dashboard (STP rate, exceptions by type/vendor) | P1 |
| F11 | Ask-your-invoices (NL → read-only SQL) | P2 |
| F12 | Tolerance tuning from reviewer feedback (suggest, not auto-apply) | P2 |

## 6. User stories & acceptance criteria

**US1 — Extraction (F2)**
*As Priya, I want invoice fields captured automatically so I don't retype them.*
- Given a text PDF, when uploaded, then vendor name, invoice no., invoice date, PO no., currency, line items (description, qty, unit price, amount), subtotal, tax lines and total are extracted.
- Given a scanned image, extraction falls back to vision and still returns the schema.
- Each field has a confidence (0–1); any required field < 0.7 raises `LOW_EXTRACTION_CONFIDENCE`.
- Output always validates against the Pydantic schema; on failure, one automatic repair retry, then `EXTRACTION_FAILED`.

**US2 — 3-way match (F3, F4)**
*As Priya, I want each invoice compared to its PO and GRN so I only review real problems.*
- Unit price within ±2% of PO price → pass; else `PRICE_VARIANCE` with % shown.
- Invoiced qty ≤ received qty (GRN) → pass; else `QTY_EXCEEDS_RECEIPT`.
- Cumulative invoiced qty ≤ PO qty → else `QTY_EXCEEDS_PO`.
- PO not found → agent searches by vendor + amount; if a likely PO is found it is *suggested*, never auto-linked; else `PO_NOT_FOUND`.
- Line sum + tax = total within ₹1 / 1 currency unit → else `TOTAL_MISMATCH`.
- The final status is computed by the rules engine; the LLM only explains.

**US3 — GST (F5)**
- Invalid GSTIN format or checksum → `GSTIN_INVALID`.
- Supplier state code ≠ buyer state code and invoice uses CGST/SGST → `TAX_TYPE_MISMATCH` (and vice versa).
- CGST ≠ SGST, or tax amount ≠ taxable value × rate (±₹1) → `TAX_AMOUNT_MISMATCH`.
- HSN/SAC not 4/6/8 digits → `HSN_INVALID`.
- GSTIN on invoice ≠ GSTIN in vendor master → `VENDOR_MISMATCH`.
- Non-Indian invoices skip GST checks; reason "GST not applicable (jurisdiction: X)" is logged.

**US4 — Fraud signals**
- Same vendor + same invoice number → `DUPLICATE_INVOICE` (BLOCKED).
- Same vendor + same total within 7 days, different number → `POSSIBLE_DUPLICATE` (EXCEPTION).
- Bank account on invoice ≠ vendor master → `BANK_DETAILS_CHANGED` (BLOCKED).

**US5 — Review (F6, F7, F8)**
- Queue sorted by severity, then amount, then age.
- Detail view shows invoice preview, extracted fields, PO/GRN side-by-side table with mismatched cells highlighted, findings with evidence, agent explanation.
- Approving a BLOCKED invoice requires an override reason (min 15 chars).
- Every action writes an audit record (who, what, when, before/after status).
- Draft email names the invoice, the PO, each discrepancy and the requested action.

## 7. Success metrics

**North star:** *Straight-through processing (STP) rate* — % of invoices cleared with zero human touch, **without** letting errors through.

| Type | Metric | Target |
|---|---|---|
| Quality (guardrail) | Exception detection recall on planted errors | ≥ 90% |
| Quality (guardrail) | False-flag rate on clean invoices | ≤ 10% |
| Quality | Field-level extraction accuracy | ≥ 90% |
| Efficiency | STP rate on clean invoices | ≥ 85% |
| Efficiency | Median processing time per invoice | < 20 s |
| Efficiency | Reviewer time per exception (est., usability test) | < 60 s |
| Business (projected) | AP hours saved / 1,000 invoices | report |
| Cost | LLM cost per invoice | < ₹2 |

Recall is a guardrail on STP: raising STP by missing errors is a failure, not a win.

## 8. Assumptions

- Invoices are PO-backed goods invoices.
- Vendor master, PO and GRN data are available (synthetic in v1).
- One buyer entity with one GSTIN state code (Maharashtra, 27) in v1.

## 9. Risks & mitigations

| Risk | Mitigation |
|---|---|
| LLM hallucinates a field value | Schema validation, confidence threshold, arithmetic cross-checks, evidence snippets |
| LLM "approves" a bad invoice | LLM has no authority over status; rules engine decides |
| Prompt injection inside invoice text | Invoice content treated as data; tools read-only; see SECURITY.md |
| Synthetic PO/GRN data looks unrealistic | Derived from real invoices; price/qty noise; documented in DATA.md |
| Over-flagging kills trust | Tolerances configurable; false-flag rate tracked as a guardrail |

## 10. Release plan

| Milestone | Scope |
|---|---|
| M1 | Extraction + schema + seed data |
| M2 | Rules engine + GST + agent tools |
| M3 | UI queue/detail + review actions + audit |
| M4 | Eval harness + README results + demo GIF |
| v2 | Tolerance learning, ERP connector stub, multi-entity GST, non-PO invoices, email inbox ingestion |

## 11. Open questions

- Should price tolerance be % only, or `max(%, absolute)` for low-value items?
- Who can override a BLOCKED invoice — any reviewer or manager only?
- Partial deliveries: invoice against GRN-to-date, or wait for full receipt?
