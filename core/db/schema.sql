CREATE TABLE vendors (
  id TEXT PRIMARY KEY, name TEXT NOT NULL, gstin TEXT, state_code TEXT,
  country TEXT, bank_account_last4 TEXT, email TEXT
);
CREATE TABLE purchase_orders (
  po_number TEXT PRIMARY KEY, vendor_id TEXT REFERENCES vendors(id),
  po_date DATE, currency TEXT, status TEXT CHECK(status IN ('OPEN','CLOSED'))
);
CREATE TABLE po_lines (
  po_number TEXT REFERENCES purchase_orders(po_number), line_no INT,
  description TEXT, hsn_sac TEXT, quantity NUMERIC, unit_price NUMERIC,
  tax_rate_pct NUMERIC, PRIMARY KEY (po_number, line_no)
);
CREATE TABLE goods_receipts (
  grn_number TEXT PRIMARY KEY, po_number TEXT REFERENCES purchase_orders(po_number),
  received_date DATE
);
CREATE TABLE grn_lines (
  grn_number TEXT REFERENCES goods_receipts(grn_number), po_line_no INT,
  quantity_received NUMERIC, PRIMARY KEY (grn_number, po_line_no)
);
CREATE TABLE invoices (
  id TEXT PRIMARY KEY, file_path TEXT, file_sha256 TEXT UNIQUE,
  vendor_id TEXT, invoice_number TEXT, invoice_date DATE, po_number TEXT,
  currency TEXT, total NUMERIC, extracted_json TEXT,
  status TEXT NOT NULL, agent_summary TEXT, email_draft TEXT, notes TEXT,
  created_at TIMESTAMP, updated_at TIMESTAMP
);
CREATE TABLE findings (
  id INTEGER PRIMARY KEY AUTOINCREMENT, invoice_id TEXT REFERENCES invoices(id),
  code TEXT, severity TEXT, line_no INT, expected TEXT, actual TEXT,
  message TEXT, source TEXT
);
CREATE TABLE agent_steps (
  id INTEGER PRIMARY KEY AUTOINCREMENT, invoice_id TEXT, step INT,
  tool_name TEXT, tool_input TEXT, tool_output TEXT, reasoning TEXT,
  latency_ms INT, input_tokens INT, output_tokens INT
);
CREATE TABLE audit_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT, invoice_id TEXT, actor TEXT,
  action TEXT, from_status TEXT, to_status TEXT, comment TEXT, at TIMESTAMP
);
CREATE TABLE ground_truth (
  invoice_id TEXT, expected_code TEXT, line_no INT
);
