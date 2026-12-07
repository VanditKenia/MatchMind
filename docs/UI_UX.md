# UI/UX — MatchMind

## 1. Design principles

1. **Exceptions first.** The default view is "what needs me", not "everything".
2. **Show evidence, not just verdicts.** Every flag shows expected vs actual and where it came from.
3. **One-click common actions.** Approve / Hold + email / Reject reachable without scrolling.
4. **Trust through transparency.** The agent trace is one click away for anyone who wants it.
5. **Calm by default.** Colour only for meaning (status/severity), never decoration.

## 2. Information architecture

```
Home (KPIs)
├── Upload
├── Queue  ← default landing for reviewers
│   └── Invoice Detail
├── Analytics
└── Ask
```

## 3. Status & severity system

| Status | Colour | Icon | Meaning |
|---|---|---|---|
| AUTO_APPROVED | Green | ✓ | All checks passed |
| EXCEPTION | Amber | ! | Needs review |
| BLOCKED | Red | ⛔ | Do not pay without override |
| ON_HOLD | Blue | ⏸ | Waiting for supplier |
| APPROVED / REJECTED | Grey | — | Closed by reviewer |
| Processing | Grey spinner | … | In pipeline |

Colour is always paired with a text label (accessibility).

## 4. Screens

### 4.1 Home
- KPI cards: Invoices processed · STP rate · Open exceptions · Blocked · Value at risk (₹ sum of BLOCKED + EXCEPTION).
- Mini chart: exceptions by type (bar).
- CTA: "Review 12 exceptions →".

### 4.2 Upload
- Drag-and-drop (PDF/PNG/JPG, ≤ 10 MB each, ≤ 50 files).
- Per-file progress row: `filename · Extracting… → Matching… → ⚠ Exception (2 findings)`.
- Errors inline: "scan.tiff — unsupported format. Use PDF, PNG or JPG."

### 4.3 Queue
- Tabs: **Needs review** (EXCEPTION + BLOCKED) · On hold · Auto-approved · All.
- Table columns: Status · Vendor · Invoice # · PO # · Amount · Top finding · Age.
- Sort default: severity → amount desc → age desc.
- Filters: vendor, exception type, date range, amount range.
- Row click → Detail.

### 4.4 Invoice Detail (the core screen)

```
┌──────────────────────────────────────────────────────────────────────┐
│ ← Queue   INV-2291 · Acme Steel Pvt Ltd · ₹4,12,300   [⚠ EXCEPTION]  │
│ [Approve] [Hold & email supplier] [Reject]                           │
├───────────────────────────────┬──────────────────────────────────────┤
│  Invoice preview (PDF page)   │  Findings (2)                         │
│  with zoom / page nav         │  ⚠ PRICE_VARIANCE · Line 2            │
│                               │    ₹1,080 vs PO ₹1,000 (+8.0%; tol 2%)│
│                               │  ⚠ TAX_TYPE_MISMATCH                  │
│                               │    Inter-state (27→29) → expect IGST  │
│                               │  Agent summary: "…"                   │
├───────────────────────────────┴──────────────────────────────────────┤
│ 3-way match table                                                     │
│ Line | Item | Inv qty | PO qty | GRN qty | Inv price | PO price | ✓/! │
│  1   | ...  |   10    |   10   |   10    |  500     |  500     |  ✓  │
│  2   | ...  |   20    |   20   |   20    | [1,080]  |  1,000   |  !  │
├──────────────────────────────────────────────────────────────────────┤
│ ▸ Extracted fields (with confidence)   ▸ GST details   ▸ Agent trace │
│ ▸ Audit history                                                       │
└──────────────────────────────────────────────────────────────────────┘
```
- Mismatched cells highlighted amber; values with confidence < 0.7 get a dotted underline + tooltip.
- **Hold & email supplier** opens a side panel with the editable draft and a Copy button.
- Approve on BLOCKED → modal: "This invoice is blocked: Bank details changed. Override reason (required)".

### 4.5 Analytics
- STP rate over time (line), exceptions by type (bar), top vendors by exception count (bar), value at risk by vendor (table).

### 4.6 Ask
- Single input: "Ask about your invoices…", example chips:
  - "Vendors with most price variances"
  - "Total value on hold"
  - "Invoices blocked this week"
- Result: table, auto chart if 2 columns (category + number), collapsible "View SQL".

## 5. States

| State | Treatment |
|---|---|
| Empty queue | "Nothing needs you right now 🎉 — 48 invoices auto-approved today." |
| Processing | Skeleton rows + step label |
| LLM error | "Couldn't read this invoice. [Retry] — or review manually." |
| Low confidence | Banner: "Some fields were hard to read — check highlighted values." |
| Ask rejected | "I can only answer read-only questions about invoices, vendors and findings." |

## 6. Microcopy rules

- Findings: `<what's wrong> · <where>` then `<actual> vs <expected> (<delta>; tolerance <x>)`.
- Use ₹ with Indian digit grouping (₹4,12,300) for INR; ISO code for others.
- Buttons are verbs: Approve, Hold & email supplier, Reject, Retry.
- No jargon without a tooltip: GRN → "Goods Receipt Note — what the warehouse received".

## 7. Accessibility

- Status never conveyed by colour alone.
- Contrast ≥ 4.5:1 for text.
- All actions keyboard reachable; tables have header labels.

## 8. Usability test plan (for PRD metric "reviewer time per exception")

- 3 participants, 5 exception invoices each, think-aloud.
- Measure time from opening detail → decision, and errors (wrong decision).
- Target < 60 s median, 0 wrong approvals of BLOCKED.
