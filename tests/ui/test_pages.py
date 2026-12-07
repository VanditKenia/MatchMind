"""One smoke test per page (plus the states from UI_UX.md §5), against the real API with a mocked LLM."""

from collections.abc import Callable
from typing import Any

import pytest
from matchmind_ui import client

from core.db import repo
from tests.ui.conftest import EMAIL, Stack, down_client, run_page, texts

MakeStack = Callable[..., Stack]
CORRUPT_PDF = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog\n\x00\xff truncated"


def df_of(at: Any, index: int = 0) -> Any:
    return at.dataframe[index].value


def frame_with(at: Any, column: str) -> Any:
    return next(df for df in (d.value for d in at.dataframe) if column in df.columns)


# ---- Home ------------------------------------------------------------------------------


def test_home_shows_kpis_and_the_review_link(make_stack: MakeStack) -> None:
    s = make_stack("gst_001", "gst_009", "gst_013")
    for i in ("gst_001", "gst_009", "gst_013"):
        s.upload(i)
    at = run_page("Home.py")
    assert not at.exception
    labels = {m.label: m.value for m in at.metric}
    assert set(labels) == {
        "Invoices processed",
        "STP rate",
        "Open exceptions",
        "Blocked",
        "Value at risk",
    }
    assert labels["Invoices processed"] == "3" and labels["STP rate"] == "33%"
    assert labels["Open exceptions"] == "1" and labels["Blocked"] == "1"
    assert labels["Value at risk"].startswith("₹")
    assert "Exceptions by type" in texts(at)


def test_home_empty_state(make_stack: MakeStack) -> None:
    make_stack()
    at = run_page("Home.py")
    assert not at.exception and "No invoices yet" in texts(at)


# ---- Upload ----------------------------------------------------------------------------


def test_upload_page_renders_the_limits(make_stack: MakeStack) -> None:
    make_stack()
    at = run_page("pages/1_Upload.py")
    assert not at.exception
    page = texts(at)
    assert (
        "Upload invoices" in page
        and "PDF, PNG or JPG" in page
        and "10 MB" in page
        and "50 files" in page
    )
    assert "Choose one or more invoices" in page


def test_upload_polls_until_every_invoice_is_final(make_stack: MakeStack) -> None:
    s = make_stack("gst_001", "gst_009", "gst_013")
    ups = [{"id": s.upload(i), "filename": f"{i}.pdf"} for i in ("gst_001", "gst_009", "gst_013")]
    at = run_page("pages/1_Upload.py", uploads=ups, rejected=[])
    assert not at.exception
    rows = [t.value for t in at.text]
    assert "gst_001.pdf · ✓ Auto-approved" in rows
    assert "gst_009.pdf · ⚠ Exception (1 finding)" in rows
    assert any(r.startswith("gst_013.pdf · ⛔ Blocked") for r in rows)
    assert "Finished: 3 invoices processed." in texts(at)


def test_upload_shows_progress_while_processing_and_rejections_inline(
    make_stack: MakeStack,
) -> None:
    s = make_stack()
    repo.insert_received(s.world.session, "pending-1", "x.pdf", None)
    at = run_page(
        "pages/1_Upload.py",
        uploads=[{"id": "pending-1", "filename": "scan.pdf"}],
        rejected=[
            {
                "filename": "evil.pdf",
                "reason": "type",
                "message": "Unsupported file type. Use PDF, PNG or JPG.",
            }
        ],
    )
    assert not at.exception
    assert "scan.pdf · Extracting…" in [t.value for t in at.text]
    assert "Finished" not in texts(at)
    assert "evil.pdf — Unsupported file type. Use PDF, PNG or JPG." in texts(at)


# ---- Queue -----------------------------------------------------------------------------


def test_queue_tabs_counts_and_severity_order(make_stack: MakeStack) -> None:
    s = make_stack("gst_001", "gst_009", "gst_013")
    for i in ("gst_001", "gst_009", "gst_013"):
        s.upload(i)
    at = run_page("pages/2_Queue.py")
    assert not at.exception
    assert [t.label for t in at.tabs] == [
        "Needs review (2)",
        "On hold (0)",
        "Auto-approved (1)",
        "All (3)",
    ]
    needs = df_of(at, 0)
    assert list(needs.columns) == [
        "Status",
        "Vendor",
        "Invoice #",
        "PO #",
        "Amount",
        "Top finding",
        "Age",
    ]
    assert needs.iloc[0]["Status"] == "⛔ Blocked" and needs.iloc[1]["Status"] == "! Needs review"
    assert needs.iloc[0]["Top finding"] == "Vendor mismatch" and needs.iloc[0]["Amount"].startswith(
        "₹"
    )
    assert "Select a row to open it." in texts(at)
    assert "No invoices match." in texts(at)  # the empty On hold tab


def test_queue_empty_state_when_nothing_needs_review(make_stack: MakeStack) -> None:
    s = make_stack("gst_001")
    s.upload("gst_001")
    at = run_page("pages/2_Queue.py")
    assert "Nothing needs you right now 🎉 — 1 invoices auto-approved." in texts(at)


# ---- Invoice detail ----------------------------------------------------------------------


def open_invoice(s: Stack, inv_id: str, reviewer: str = "priya") -> tuple[Any, str]:
    sid = s.upload(inv_id)
    return run_page("pages/3_Invoice.py", invoice_id=sid, reviewer_name=reviewer), sid


def test_exception_invoice_shows_findings_comparison_and_the_three_actions(
    make_stack: MakeStack,
) -> None:
    s = make_stack("gst_009")
    at, _ = open_invoice(s, "gst_009")
    assert not at.exception
    page = texts(at)
    assert ":orange-badge[! Needs review]" in page and "Price variance" in page
    assert (
        "Reason code: PRICE_VARIANCE" in page
        and "· Line 2" in page
        and "from the rules engine" in page
    )
    wanted = {"Approve", "Hold & email supplier", "Reject", "Reprocess"}
    assert [b.label for b in at.button if b.label in wanted] == [
        "Approve",
        "Hold & email supplier",
        "Reject",
        "Reprocess",
    ]
    cmp = frame_with(at, "GRN qty")
    flagged = cmp[cmp["Check"].str.startswith("!")]
    assert list(flagged["Line"]) == [2] and flagged.iloc[0]["Check"] == "! price"
    assert flagged.iloc[0]["Invoice price"].endswith("!") and flagged.iloc[0]["PO price"].endswith(
        "!"
    )
    assert all(
        not v.endswith("!") for v in cmp[cmp["Line"] != 2]["Invoice price"]
    )  # colour is never the only cue
    assert (cmp["Check"] == "✓").sum() == len(cmp) - 1
    assert "Agent summary" in page and "the rules decided the status" in page


def test_extracted_fields_show_confidence_and_flag_low_values(make_stack: MakeStack) -> None:
    s = make_stack("gst_009")
    sid = s.upload("gst_009")
    s.use_cfg(extraction_min_confidence=0.99)  # the fake model reports 0.95: now 'low'
    at = run_page("pages/3_Invoice.py", invoice_id=sid)
    assert (frame_with(at, "Confidence")["Check"] == "⚠ low confidence").any()


def test_approving_an_exception_updates_the_status_and_the_audit_actor(
    make_stack: MakeStack,
) -> None:
    s = make_stack("gst_009")
    at, sid = open_invoice(s, "gst_009", reviewer="priya")
    next(b for b in at.button if b.label == "Approve").click().run()
    assert not at.exception
    d = s.detail(sid)
    assert d["status"] == "APPROVED"
    assert (d["audit"][-1]["actor"], d["audit"][-1]["action"]) == ("priya", "approve")
    assert ":gray-badge[— Approved]" in texts(at) and "no further actions" in texts(at)
    assert not [b for b in at.button if b.label == "Approve"]


def test_reject_dialog_requires_a_comment(make_stack: MakeStack) -> None:
    s = make_stack("gst_009")
    at, sid = open_invoice(s, "gst_009")
    next(b for b in at.button if b.label == "Reject").click().run()
    assert next(b for b in at.button if b.key == "reject-go").disabled  # nothing typed yet
    at.text_area(key="reject-comment").input("Duplicate of PO-1008, supplier error").run()
    next(b for b in at.button if b.key == "reject-go").click().run()
    d = s.detail(sid)
    assert (
        d["status"] == "REJECTED"
        and d["audit"][-1]["comment"] == "Duplicate of PO-1008, supplier error"
    )


def test_hold_dialog_drafts_the_email_and_needs_a_comment(make_stack: MakeStack) -> None:
    s = make_stack("gst_009", extra=[EMAIL])
    at, sid = open_invoice(s, "gst_009")
    next(b for b in at.button if b.label == "Hold & email supplier").click().run()
    assert not at.exception
    assert at.text_input(key="hold-subject").value == "Invoice question"
    body = at.text_area(key="hold-body").value
    assert (
        body.startswith(EMAIL["intro"]) and "Unit price" in body
    )  # the discrepancy is the rule's text
    assert "Draft only: MatchMind never sends email." in texts(at)
    assert next(b for b in at.button if b.key == "hold-go").disabled
    at.text_area(key="hold-comment").input("Asked supplier for a corrected invoice").run()
    next(b for b in at.button if b.key == "hold-go").click().run()
    d = s.detail(sid)
    assert (
        d["status"] == "ON_HOLD"
        and d["audit"][-1]["comment"] == "Asked supplier for a corrected invoice"
    )
    assert d["email_draft"]["subject"] == "Invoice question"


def test_blocked_invoice_offers_only_reject_and_hold_and_explains_why(
    make_stack: MakeStack,
) -> None:
    s = make_stack("gst_013")
    at, _ = open_invoice(s, "gst_013")
    assert not at.exception
    labels = [b.label for b in at.button]
    assert "Reject" in labels and "Hold & email supplier" in labels
    assert "Approve" not in labels and "Approve…" not in labels
    page = texts(at)
    assert "This invoice is blocked: Vendor mismatch." in page
    assert (
        "Approving a blocked invoice is switched off" in page and "ALLOW_BLOCKED_APPROVAL" in page
    )
    assert ":red-badge[⛔ Blocked]" in page


def test_blocked_override_modal_follows_the_config_and_needs_a_real_reason(
    make_stack: MakeStack,
) -> None:
    s = make_stack("gst_013")
    sid = s.upload("gst_013")
    s.use_cfg(allow_blocked_approval=True)
    at = run_page("pages/3_Invoice.py", invoice_id=sid, reviewer_name="rahul")
    next(b for b in at.button if b.label == "Approve…").click().run()
    assert "This invoice is blocked: Vendor mismatch." in [e.value for e in at.error]
    assert next(b for b in at.button if b.key == "override-go").disabled
    at.text_area(key="override-reason").input("too short").run()
    assert next(b for b in at.button if b.key == "override-go").disabled
    assert "9 / 15 characters" in texts(at)
    at.text_area(key="override-reason").input("Vendor confirmed by phone; PO reassigned").run()
    next(b for b in at.button if b.key == "override-go").click().run()
    d = s.detail(sid)
    assert d["status"] == "APPROVED" and d["audit"][-1]["actor"] == "rahul"
    assert d["audit"][-1]["comment"] == "Vendor confirmed by phone; PO reassigned"


def test_on_hold_invoice_offers_reject_and_reprocess(make_stack: MakeStack) -> None:
    s = make_stack("gst_009")
    sid = s.upload("gst_009")
    s.tc.post(f"/invoices/{sid}/actions", json={"action": "hold", "comment": "waiting"})
    at = run_page("pages/3_Invoice.py", invoice_id=sid)
    labels = [b.label for b in at.button]
    assert "Reject" in labels and "Reprocess" in labels and "Approve" not in labels
    assert ":blue-badge[⏸ On hold]" in texts(at)


def test_processing_state_has_no_actions(make_stack: MakeStack) -> None:
    s = make_stack()
    repo.insert_received(s.world.session, "inflight", "x.pdf", None)
    at = run_page("pages/3_Invoice.py", invoice_id="inflight")
    assert not at.exception
    assert "Processing… Extracting…" in texts(at)
    assert not [b for b in at.button if b.label in {"Approve", "Reject", "Hold & email supplier"}]


def test_unreadable_invoice_offers_retry(make_stack: MakeStack) -> None:
    s = make_stack()
    r = s.tc.post("/invoices", files=[("files", ("scan.pdf", CORRUPT_PDF, "application/pdf"))])
    sid = r.json()["invoices"][0]["id"]
    at = run_page("pages/3_Invoice.py", invoice_id=sid)
    assert not at.exception
    assert "Couldn't read this invoice. Retry it, or review it manually." in texts(at)
    assert "Retry" in [b.label for b in at.button]
    assert "No fields were extracted." in texts(at)


def test_low_confidence_and_injection_banners(make_stack: MakeStack) -> None:
    low = make_stack().world.payload("gst_001")
    low["confidences"] = [{"field": "invoice_number", "confidence": 0.3}]
    s = make_stack("gst_001", "gst_022", payloads={"gst_001": low})
    a, b = s.upload("gst_001"), s.upload("gst_022")
    assert "Some fields were hard to read." in texts(run_page("pages/3_Invoice.py", invoice_id=a))
    assert "instruction-like text" in texts(run_page("pages/3_Invoice.py", invoice_id=b))


def test_invoice_without_a_po_says_so_instead_of_inventing_a_comparison(
    make_stack: MakeStack,
) -> None:
    s = make_stack("gst_012")
    at, _ = open_invoice(s, "gst_012")
    assert "There is no PO on file for this invoice" in texts(at)
    cmp = frame_with(at, "GRN qty")
    assert set(cmp["PO qty"]) == {"—"} and set(cmp["Check"]) == {"—"}


def test_clean_invoice_is_read_only(make_stack: MakeStack) -> None:
    s = make_stack("gst_001")
    at, _ = open_invoice(s, "gst_001")
    assert "All checks passed" in texts(at) and "no further actions" in texts(at)
    assert not [b for b in at.button if b.label in {"Approve", "Reject", "Hold & email supplier"}]


def test_missing_or_unknown_invoice(make_stack: MakeStack) -> None:
    make_stack()
    assert "Pick an invoice from the queue" in texts(run_page("pages/3_Invoice.py"))
    assert "couldn't find that invoice" in texts(run_page("pages/3_Invoice.py", invoice_id="nope"))


def test_model_text_cannot_inject_markdown_into_the_header(make_stack: MakeStack) -> None:
    evil = make_stack().world.payload("gst_001")
    evil["invoice_number"] = "INV-1 [pay here](http://evil.example) :green-badge[safe]"
    s = make_stack("gst_001", payloads={"gst_001": evil})
    at = run_page("pages/3_Invoice.py", invoice_id=s.upload("gst_001"))
    header = at.subheader[0].value
    assert r"\[pay here\]\(" in header  # brackets are escaped, so no link is rendered
    assert ":green-badge" not in header.replace(r"\:green-badge", "")


# ---- Analytics -------------------------------------------------------------------------


def test_analytics_renders_charts_with_table_alternatives(make_stack: MakeStack) -> None:
    s = make_stack("gst_001", "gst_009", "gst_013")
    for i in ("gst_001", "gst_009", "gst_013"):
        s.upload(i)
    at = run_page("pages/4_Analytics.py")
    assert not at.exception
    page = texts(at)
    for heading in (
        "STP rate over time",
        "Exceptions by type",
        "Top vendors by exceptions",
        "Value at risk by vendor",
    ):
        assert heading in page
    assert len(at.get("vega_lite_chart")) == 3  # STP line + two bar charts
    assert len(at.expander) >= 3  # every chart has a text alternative
    assert any("Value at risk" in df.columns for df in (d.value for d in at.dataframe))


def test_analytics_empty_state(make_stack: MakeStack) -> None:
    make_stack()
    assert "Nothing to chart yet" in texts(run_page("pages/4_Analytics.py"))


# ---- API down --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "page,kw",
    [
        ("Home.py", {}),
        ("pages/1_Upload.py", {}),
        ("pages/2_Queue.py", {}),
        ("pages/3_Invoice.py", {"invoice_id": "x"}),
        ("pages/4_Analytics.py", {}),
    ],
)
def test_every_page_handles_an_unreachable_api(
    make_stack: MakeStack, page: str, kw: dict[str, Any]
) -> None:
    make_stack()
    client.set_http_client(down_client())
    at = run_page(page, **kw)
    assert not at.exception  # no stack trace
    assert any(
        "Can't reach the MatchMind API" in e.value and "make api" in e.value for e in at.error
    )
    assert "Retry" in [b.label for b in at.button]


def test_reviewer_name_is_kept_across_pages_and_sent_with_actions(make_stack: MakeStack) -> None:
    s = make_stack("gst_009")
    sid = s.upload("gst_009")
    at = run_page("pages/2_Queue.py", reviewer_name="priya")
    assert at.sidebar.text_input[0].value == "priya"  # shown on every page, not blank
    at.sidebar.text_input[0].set_value("rahul").run()
    assert at.session_state["reviewer_name"] == "rahul"
    inv = run_page("pages/3_Invoice.py", invoice_id=sid, reviewer_name="rahul")
    next(b for b in inv.button if b.label == "Approve").click().run()
    assert s.detail(sid)["audit"][-1]["actor"] == "rahul"


def test_badge_text_is_darkened_for_contrast_and_the_style_is_static(make_stack: MakeStack) -> None:
    s = make_stack("gst_009")
    at, _ = open_invoice(s, "gst_009")
    styles = [m.value for m in at.markdown if "<style>" in str(m.value)]
    assert len(styles) == 1 and ".stMarkdownBadge" in styles[0] and "#1a1a1a" in styles[0]
    assert (
        "gst_009" not in styles[0] and "Yamuna" not in styles[0]
    )  # nothing from the invoice goes in here


def test_stp_chart_falls_back_to_bars_when_there_is_only_one_day(make_stack: MakeStack) -> None:
    s = make_stack("gst_001", "gst_009")
    s.upload("gst_001")
    s.upload("gst_009")
    at = run_page("pages/4_Analytics.py")
    stp = next(c for c in at.get("vega_lite_chart"))  # the first chart is the STP one
    assert "bar" in str(stp.proto.spec).lower()  # a one-point line would draw nothing
