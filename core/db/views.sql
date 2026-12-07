-- The only objects "Ask your invoices" may query (TRD §9, SECURITY T4). Safe columns only:
-- no bank digits, vendor emails, file paths, extracted JSON, notes, email drafts, agent
-- summaries, audit or trace rows. `total` is a real number so comparisons and sums work.
CREATE VIEW IF NOT EXISTS v_invoices AS
SELECT i.id AS id, i.status AS status, i.invoice_number AS invoice_number,
       i.invoice_date AS invoice_date, i.po_number AS po_number, i.currency AS currency,
       CAST(i.total AS REAL) AS total, i.vendor_id AS vendor_id, v.name AS vendor_name,
       i.created_at AS created_at, i.updated_at AS updated_at
FROM invoices i LEFT JOIN vendors v ON v.id = i.vendor_id;

CREATE VIEW IF NOT EXISTS v_findings AS
SELECT f.id AS id, f.invoice_id AS invoice_id, i.invoice_number AS invoice_number,
       v.name AS vendor_name, f.code AS code, f.severity AS severity, f.line_no AS line_no,
       f.expected AS expected, f.actual AS actual, f.message AS message
FROM findings f JOIN invoices i ON i.id = f.invoice_id LEFT JOIN vendors v ON v.id = i.vendor_id;

CREATE VIEW IF NOT EXISTS v_vendors AS
SELECT id AS id, name AS name, gstin AS gstin, state_code AS state_code, country AS country
FROM vendors;
