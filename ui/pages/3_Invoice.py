"""Invoice Detail: the core screen (UI_UX.md §4.4)."""

import time
from typing import Any

import pandas as pd
import pymupdf
import streamlit as st
from matchmind_ui import client, fmt, widgets

reviewer = widgets.setup("Invoice")

invoice_id = st.session_state.get("invoice_id") or st.query_params.get("id")
if not invoice_id:
    widgets.empty("Pick an invoice from the queue to review it.")
    widgets.link("pages/2_Queue.py", "Go to the queue →")
    st.stop()
st.session_state["invoice_id"] = invoice_id
st.query_params["id"] = invoice_id  # a shareable link to this invoice

try:
    cfg = client.config()
    d = client.detail(invoice_id)
except client.ApiError as err:
    if err.status == 404:
        st.error("We couldn't find that invoice. It may have been removed.")
        widgets.link("pages/2_Queue.py", "← Back to the queue")
        st.stop()
    widgets.api_error(err)
    st.stop()

status: str = d["status"]
ex: dict[str, Any] | None = d["extracted"]
findings: list[dict[str, Any]] = d["findings"]
codes = {f["code"] for f in findings}

if flash := st.session_state.pop("flash", None):
    st.toast(flash)


# ---------- header -------------------------------------------------------------------------
widgets.link("pages/2_Queue.py", "← Queue")
title_bits = [
    ex["invoice_number"] if ex else "Invoice",
    (d["vendor"]["name"] if d["vendor"] else (ex or {}).get("vendor_name")) or "Unknown vendor",
    fmt.money(ex["total"], ex["currency"]) if ex else "",
]
h1, h2 = st.columns([5, 2])
h1.subheader(fmt.safe(" · ".join(b for b in title_bits if b)))
h2.markdown(fmt.status_markdown(status))

if status in ("RECEIVED", "EXTRACTED"):
    widgets.processing(f"Processing… {fmt.progress_text(status)} This page updates by itself.")
    if widgets.AUTO_REFRESH:
        time.sleep(widgets.POLL_SECONDS)
        st.rerun()
    st.stop()


# ---------- helpers ------------------------------------------------------------------------
def do_action(action: str, comment: str | None) -> bool:
    try:
        client.act(invoice_id, action, comment, reviewer)
    except client.ApiError as err:
        st.error(err.message)  # e.g. 409: someone else got there first
        return False
    st.session_state["flash"] = {
        "approve": "Approved.",
        "reject": "Rejected.",
        "hold": "Put on hold.",
    }[action]
    close_dialog()
    return True


def blocking_reason() -> str:
    blocks = [f for f in findings if f["severity"] == "BLOCK"]
    return ", ".join(fmt.code_title(f["code"]) for f in blocks) or "it has a blocking finding"


# Dialogs are driven by session state (not by "the button was just clicked"), so they survive the
# reruns caused by typing in them, and closing the dialog clears the flag.
def open_dialog(name: str) -> None:
    st.session_state["dialog"] = (invoice_id, name)


def close_dialog() -> None:
    st.session_state.pop("dialog", None)


@st.dialog("Reject invoice", on_dismiss=close_dialog)
def reject_dialog() -> None:
    st.write("Rejecting closes this invoice. Say why, so the next person knows.")
    comment = st.text_area("Comment (required)", key="reject-comment")
    if st.button("Reject invoice", type="primary", disabled=not comment.strip(), key="reject-go"):
        if do_action("reject", comment):
            st.rerun()


@st.dialog("Override: approve a blocked invoice", on_dismiss=close_dialog)
def override_dialog() -> None:
    st.error(f"This invoice is blocked: {blocking_reason()}.")
    need = cfg["override_min_chars"]
    reason = st.text_area("Override reason (required)", key="override-reason")
    st.caption(
        f"{len(reason.strip())} / {need} characters minimum. This is recorded in the audit log."
    )
    ok = len(reason.strip()) >= need
    if st.button("Approve anyway", type="primary", disabled=not ok, key="override-go"):
        if do_action("approve", reason):
            st.rerun()


@st.dialog("Hold and email supplier", width="large", on_dismiss=close_dialog)
def hold_dialog() -> None:
    key = f"draft-{invoice_id}"
    if key not in st.session_state:
        with st.spinner("Drafting the email…"):
            try:
                st.session_state[key] = client.email_draft(invoice_id, reviewer)
            except client.ApiError as err:
                st.session_state[key] = {"error": err.message}
    draft = st.session_state[key]
    if "error" in draft:
        st.info(f"{draft['error']} You can still put the invoice on hold.")
    else:
        st.caption(
            f"To: {draft.get('to') or '(no email on file)'} · Draft only: MatchMind never sends email."
        )
        if draft.get("source") == "template":
            st.caption(
                "Standard wording: the live model is unavailable or the demo's hourly limit was "
                "reached. The list of points is still the rules' own."
            )
        subject = st.text_input("Subject", value=draft["subject"], key="hold-subject")
        body = st.text_area("Body", value=draft["body"], height=280, key="hold-body")
        st.caption("Copy-ready text (use the copy icon):")
        st.code(f"Subject: {subject}\n\n{body}", language=None, wrap_lines=True)
    comment = st.text_area("Comment (required)", key="hold-comment", help="Why is this on hold?")
    if st.button("Hold invoice", type="primary", disabled=not comment.strip(), key="hold-go"):
        if do_action("hold", comment):
            st.session_state.pop(key, None)
            st.rerun()


def render_actions() -> None:
    allow_blocked = cfg["allow_blocked_approval"]
    if status == "EXCEPTION":
        c = st.columns([1, 2, 1, 1, 3])
        if c[0].button("Approve", type="primary", key="approve"):
            if do_action("approve", None):
                st.rerun()
        c[1].button("Hold & email supplier", key="hold", on_click=open_dialog, args=("hold",))
        c[2].button("Reject", key="reject", on_click=open_dialog, args=("reject",))
    elif status == "BLOCKED":
        c = st.columns([2, 1, 1, 3])
        c[0].button("Hold & email supplier", key="hold", on_click=open_dialog, args=("hold",))
        c[1].button("Reject", key="reject", on_click=open_dialog, args=("reject",))
        if allow_blocked:
            c[2].button("Approve…", key="override", on_click=open_dialog, args=("override",))
        else:
            st.info(
                "Approving a blocked invoice is switched off in this setup, so only Reject and "
                "Hold are offered. Hold it and contact the supplier, or reject it. "
                "(Setting: ALLOW_BLOCKED_APPROVAL.)"
            )
    elif status == "ON_HOLD":
        c = st.columns([1, 5])
        c[0].button("Reject", key="reject", on_click=open_dialog, args=("reject",))
        st.caption("Waiting for the supplier. When a corrected invoice arrives, reprocess it.")
    else:
        st.caption(
            f"This invoice is {fmt.STATUS.get(status, ('', status, ''))[1].lower()}: no further actions."
        )
        return
    if status in ("EXCEPTION", "BLOCKED", "ON_HOLD") and st.button("Reprocess", key="reprocess"):
        try:
            client.reprocess(invoice_id, reviewer)
            st.session_state["flash"] = "Reprocessing…"
            st.rerun()
        except client.ApiError as err:
            st.error(err.message)

    open_now = st.session_state.get("dialog")
    if open_now and open_now[0] == invoice_id:
        {"reject": reject_dialog, "override": override_dialog, "hold": hold_dialog}[open_now[1]]()


# ---------- banners ------------------------------------------------------------------------
if "recorded run" in (d.get("notes") or ""):
    st.info(
        "Processed from a recorded model run (the live model was busy or the demo's hourly limit "
        "was reached). The extracted fields and the explanation are the model's recorded output; "
        "the checks, the status and the audit trail were computed just now."
    )
if "EXTRACTION_FAILED" in codes:
    st.error("Couldn't read this invoice. Retry it, or review it manually.")
    if st.button("Retry", key="retry-extraction"):
        try:
            client.reprocess(invoice_id, reviewer)
            st.rerun()
        except client.ApiError as err:
            st.error(err.message)
if status == "BLOCKED":
    st.error(f"This invoice is blocked: {blocking_reason()}.")
if "LOW_EXTRACTION_CONFIDENCE" in codes:
    st.warning("Some fields were hard to read. Check the values marked ⚠.")
if "PROMPT_INJECTION_SUSPECTED" in codes:
    st.warning("This document contains instruction-like text. It was treated as data and ignored.")

render_actions()
st.divider()

# ---------- file beside findings / extracted fields -----------------------------------------
left, right = st.columns([5, 6])

with left:
    st.markdown("**Original document**")
    try:
        raw, mime = client.file_bytes(invoice_id)
    except client.ApiError as err:
        st.warning(f"The original file isn't available. {err.message}")
        raw, mime = b"", ""
    if mime == "application/pdf" and raw:
        try:
            doc = pymupdf.open(stream=raw, filetype="pdf")
            n = min(doc.page_count, 20)
            zoom = st.slider(
                "Zoom", 50, 200, 100, step=10, key="zoom", help="Percent of normal size"
            )
            page = st.number_input("Page", 1, max(n, 1), 1, key="page") if n > 1 else 1
            pg = doc[int(page) - 1]
            clip = (
                pg.rect
            )  # crop the blank margins of a text page so the preview is not mostly white
            if blocks := pg.get_text("blocks"):
                box = pymupdf.Rect(blocks[0][:4])
                for b in blocks[1:]:
                    box.include_rect(pymupdf.Rect(b[:4]))
                clip = pymupdf.Rect(
                    max(pg.rect.x0, box.x0 - 24),
                    max(pg.rect.y0, box.y0 - 24),
                    min(pg.rect.x1, box.x1 + 24),
                    min(pg.rect.y1, box.y1 + 24),
                )
            png = pg.get_pixmap(dpi=int(1.4 * zoom), clip=clip).tobytes("png")
            st.image(png, caption=f"Page {int(page)} of {doc.page_count}", width="stretch")
        except Exception:  # noqa: BLE001 - a broken PDF just means no preview
            st.warning("This PDF can't be previewed.")
    elif raw:
        st.image(raw, width="stretch")

with right:
    t_find, t_fields = st.tabs([f"Findings ({len(findings)})", "Extracted fields"])
    with t_find:
        if not findings:
            st.success("✓ All checks passed. Nothing to review.")
        for f in sorted(
            findings, key=lambda x: {"BLOCK": 0, "WARN": 1, "INFO": 2}.get(x["severity"], 3)
        ):
            where = f" · Line {f['line_no']}" if f["line_no"] else ""
            st.markdown(
                f"{fmt.severity_markdown(f['severity'])} **{fmt.code_title(f['code'])}**{where}"
            )
            st.text(f["message"])
            st.caption(f"Reason code: {f['code']} · from the rules engine")
        summ = d["agent_summary"]
        if summ["summary"]:
            st.markdown("**Agent summary**")
            st.text(summ["summary"])
            if summ["reviewer_hint"]:
                st.text(f"Look at first: {summ['reviewer_hint']}")
            if summ["suggested_po"]:
                st.info(f"Suggested PO (not linked): {summ['suggested_po']}")
            st.caption("The agent explains; the rules decided the status.")
    with t_fields:
        if not ex:
            widgets.empty("No fields were extracted.")
        else:
            conf = {c["field"]: c["confidence"] for c in ex["confidences"]}
            low = cfg["min_extraction_confidence"]
            labels = [
                ("Vendor", "vendor_name"),
                ("Vendor GSTIN", "vendor_gstin"),
                ("Invoice number", "invoice_number"),
                ("Invoice date", "invoice_date"),
                ("PO number", "po_number"),
                ("Currency", "currency"),
                ("Subtotal", "subtotal"),
                ("Total", "total"),
                ("Buyer GSTIN", "buyer_gstin"),
                ("Place of supply", "place_of_supply_state_code"),
                ("Jurisdiction", "jurisdiction"),
                ("Bank account (last 4)", "vendor_bank_account_last4"),
            ]
            rows = []
            for label, key in labels:
                c = conf.get(key)
                rows.append(
                    {
                        "Field": label,
                        "Value": "—" if ex.get(key) in (None, "") else str(ex[key]),
                        "Confidence": f"{c:.2f}" if c is not None else "—",
                        "Check": "⚠ low confidence" if c is not None and c < low else "",
                    }
                )
            st.dataframe(
                pd.DataFrame(rows),
                hide_index=True,
                width="stretch",
                column_config={
                    "Field": st.column_config.Column(
                        "Field", help="GSTIN: " + fmt.GLOSSARY["GSTIN"]
                    )
                },
            )
            st.markdown("**Lines**")
            st.dataframe(
                pd.DataFrame(
                    [
                        {
                            "#": ln["line_no"],
                            "Description": ln["description"],
                            "HSN/SAC": ln["hsn_sac"] or "—",
                            "Qty": fmt.quantity(ln["quantity"]),
                            "Unit price": fmt.number(ln["unit_price"], 2),
                            "Amount": fmt.number(ln["amount"], 2),
                        }
                        for ln in ex["line_items"]
                    ]
                ),
                hide_index=True,
                width="stretch",
                column_config={
                    "HSN/SAC": st.column_config.Column("HSN/SAC", help=fmt.GLOSSARY["HSN"])
                },
            )

# ---------- Invoice vs PO vs GRN -------------------------------------------------------------
st.subheader("Invoice, PO and GRN side by side")
LABEL = {"price": "price", "qty_receipt": "qty vs GRN", "qty_po": "qty vs PO"}
CELLS = {
    "price": ["Invoice price", "PO price"],
    "qty_receipt": ["Invoice qty", "GRN qty"],
    "qty_po": ["Invoice qty", "PO qty"],
}
if d["comparison"]:
    if not d["po"]:
        st.info("There is no PO on file for this invoice, so there is nothing to compare against.")
    rows, flagged = [], []
    for r in d["comparison"]:
        no_po = r["po_qty"] is None
        rows.append(
            {
                "Line": r["line_no"],
                "Item": r["description"],
                "Invoice qty": fmt.quantity(r["inv_qty"]),
                "PO qty": "—" if no_po else fmt.quantity(r["po_qty"]),
                "GRN qty": "—" if no_po else fmt.quantity(r["grn_qty"]),
                "Invoice price": fmt.number(r["inv_price"], 2),
                "PO price": "—" if no_po else fmt.number(r["po_price"], 2),
                "Check": (
                    "—"
                    if no_po
                    else ("✓" if not r["flags"] else "! " + ", ".join(LABEL[f] for f in r["flags"]))
                ),
            }
        )
        flagged.append({c for f in r["flags"] for c in CELLS[f]})
    df = pd.DataFrame(rows)
    for i, cells in enumerate(flagged):  # a "!" in the text as well as the amber fill
        for c in cells:
            df.loc[i, c] = f"{df.loc[i, c]} !"
    amber = "background-color: #ffe08a; color: #1f1f1f; font-weight: 600"
    styled = df.style.apply(
        lambda _: pd.DataFrame(
            [[amber if c in cells else "" for c in df.columns] for cells in flagged],
            columns=df.columns,
        ),
        axis=None,
    )
    st.dataframe(
        styled,
        hide_index=True,
        width="stretch",
        column_config={
            "GRN qty": st.column_config.Column("GRN qty", help=fmt.GLOSSARY["GRN"]),
            "PO qty": st.column_config.Column("PO qty", help=fmt.GLOSSARY["PO"]),
        },
    )
    st.caption(
        "Amber cells with “!” are where the rules found a mismatch. GRN = " + fmt.GLOSSARY["GRN"]
    )
else:
    widgets.empty("No lines to compare.")

# ---------- details -----------------------------------------------------------------------------
with st.expander("GST details"):
    if ex:
        st.dataframe(
            pd.DataFrame(
                [
                    {"Item": "Supplier GSTIN", "Value": ex["vendor_gstin"] or "—"},
                    {"Item": "Buyer GSTIN", "Value": ex["buyer_gstin"] or "—"},
                    {
                        "Item": "Place of supply (state code)",
                        "Value": ex["place_of_supply_state_code"] or "—",
                    },
                    {"Item": "Jurisdiction", "Value": ex["jurisdiction"]},
                ]
            ),
            hide_index=True,
            width="stretch",
        )
        st.dataframe(
            pd.DataFrame(
                [
                    {
                        "Tax": t["type"],
                        "Rate %": t["rate_pct"] or "—",
                        "Amount": fmt.number(t["amount"], 2),
                    }
                    for t in ex["taxes"]
                ]
            ),
            hide_index=True,
            width="stretch",
        )
    st.caption(fmt.GLOSSARY["GSTIN"] + " " + fmt.GLOSSARY["ITC"])

with st.expander(
    f"Agent steps ({len([s for s in d['agent_steps'] if not (s['tool_name'] or '').startswith('llm:')])})"
):
    calls = [
        s
        for s in d["agent_steps"]
        if (s["tool_name"] or "").startswith("llm:") or s["input_tokens"]
    ]
    st.caption(
        f"{len(calls)} model call(s), {sum(s['input_tokens'] + s['output_tokens'] for s in d['agent_steps']):,} tokens."
    )
    for s in d["agent_steps"]:
        if not s["tool_name"] or s["tool_name"].startswith("llm:"):
            if s["reasoning"] and not (s["tool_name"] or "").startswith("llm:"):
                st.text(f"Final answer: {s['reasoning'][:600]}")
            continue
        st.markdown(f"**{s['step']}. {fmt.safe(s['tool_name'])}**")
        if s["reasoning"]:
            st.text(s["reasoning"][:400])
        st.code((s["tool_input"] or "")[:600], language="json")
        st.code((s["tool_output"] or "")[:1200], language="json")
    if d["notes"]:
        st.markdown("**Notes**")
        st.text(d["notes"])

with st.expander("Supplier email draft"):
    draft = d["email_draft"]
    if draft:
        st.code(f"Subject: {draft['subject']}\n\n{draft['body']}", language=None, wrap_lines=True)
        st.caption("Draft only: MatchMind never sends email.")
    else:
        st.caption("No draft yet. Use “Hold & email supplier” to create one.")

with st.expander(f"Audit history ({len(d['audit'])})"):
    st.dataframe(
        pd.DataFrame(
            [
                {
                    "When": a["at"],
                    "Who": a["actor"],
                    "Action": a["action"],
                    "From": a["from_status"],
                    "To": a["to_status"],
                    "Comment": a["comment"] or "",
                }
                for a in d["audit"]
            ]
        ),
        hide_index=True,
        width="stretch",
    )
