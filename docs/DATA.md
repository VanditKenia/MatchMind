# Data — MatchMind

## 1. Sources

| Source | What | Use | Notes |
|---|---|---|---|
| **DocILE** (Rossum) | Real business documents, mostly invoices, with field annotations | Real-world extraction + matching | Download requires accepting the dataset terms / access token via the official repo. Do **not** commit raw files. Use 25–40 annotated invoices. |
| **Kaggle / Hugging Face invoice datasets** (fallback) | Invoice images/PDFs | Backup if DocILE access is slow | Check each dataset's licence |
| **Generated Indian GST invoices** | 15–20 PDFs made by `scripts/make_gst_invoices.py` (reportlab) | Exercise GST rules | Valid GSTINs generated with the checksum function; mix of intra-state and inter-state |

## 2. Building the seed DB (`scripts/build_seed.py`)

For each selected invoice:
1. Use DocILE **annotations** (not our extractor) to get vendor, lines, totals → this is the ground truth for field accuracy.
2. Create a **vendor** row (name, country, GSTIN if Indian, random bank last4).
3. Create a **PO** whose lines equal the invoice lines (qty, unit price), PO number = invoice's PO ref if present, else `PO-<seq>` and write it into the label.
4. Create a **GRN** receiving the full PO quantity.
5. Add realism noise to **clean** records that stays within tolerance (e.g., PO price ±0.5%).
6. Add 20 extra unrelated POs (distractors) so `search_purchase_orders` has to work.

Seed is deterministic: `random.seed(42)`.

## 3. Error injection catalogue (`scripts/inject_errors.py`)

~35–40% of invoices get exactly one planted error (a few get two). The error is planted in the **PO/GRN/vendor master** (or by duplicating a file), so the real invoice stays untouched.

| Error | How it's planted | Expected code |
|---|---|---|
| Price variance | PO unit price lowered 5–15% on one line | `PRICE_VARIANCE` |
| Short receipt | GRN qty reduced on one line | `QTY_EXCEEDS_RECEIPT` |
| Over-billing vs PO | PO qty reduced below invoiced | `QTY_EXCEEDS_PO` |
| Missing PO | PO deleted (similar PO kept as distractor) | `PO_NOT_FOUND` |
| Vendor mismatch | PO assigned to another vendor | `VENDOR_MISMATCH` |
| Exact duplicate | Same file uploaded twice / same number re-labelled | `DUPLICATE_INVOICE` |
| Near duplicate | Copy with new invoice no., same amount, date +3 days | `POSSIBLE_DUPLICATE` |
| Bank change | Vendor master bank last4 changed | `BANK_DETAILS_CHANGED` |
| GST: wrong tax type | GST invoice generated with CGST+SGST for inter-state | `TAX_TYPE_MISMATCH` |
| GST: bad GSTIN | Checksum char altered | `GSTIN_INVALID` |
| GST: tax arithmetic | CGST ≠ SGST | `TAX_AMOUNT_MISMATCH` |

Recommended mix for ~50 invoices: 30 clean, 20 with errors covering every code at least once.

## 4. Ground-truth format

`ground_truth` table + `eval/labels/<invoice_id>.json`:
```json
{
  "invoice_id": "docile_00231",
  "fields": {"invoice_number": "INV-2291", "total": "4123.00", "po_number": "PO-1042"},
  "expected_findings": [{"code": "PRICE_VARIANCE", "line_no": 2}],
  "expected_status": "EXCEPTION"
}
```

## 5. Data dictionary (key fields)

| Field | Type | Notes |
|---|---|---|
| `po_number` | text | `PO-` prefix for generated |
| `unit_price` | Decimal(2) | in PO currency |
| `quantity` | Decimal(3) | supports kg / litre |
| `gstin` | char(15) | validated |
| `state_code` | char(2) | GST state code |
| `bank_account_last4` | char(4) | never full number |

## 6. Licensing & ethics

- Raw dataset files stay local (`data/raw/` is gitignored); the README credits DocILE.
- No personal data beyond what is in the public benchmark; generated vendors use fictitious names.
