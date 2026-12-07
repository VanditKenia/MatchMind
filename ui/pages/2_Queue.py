import pandas as pd
import streamlit as st
from matchmind_ui import client, fmt, widgets

widgets.setup("Queue")
st.title("Queue")

TABS = [  # (label, status filter sent to the API)
    ("Needs review", "EXCEPTION,BLOCKED"),
    ("On hold", "ON_HOLD"),
    ("Auto-approved", "AUTO_APPROVED"),
    ("All", None),
]
try:
    counts = client.metrics()["by_status"]
except client.ApiError as err:
    widgets.api_error(err)
    st.stop()


def count_for(flt: str | None) -> int:
    if flt is None:
        return sum(counts.values())
    return sum(counts.get(s, 0) for s in flt.split(","))


with st.expander("Filters"):
    c1, c2, c3 = st.columns(3)
    vendor = c1.text_input("Vendor", help="Part of the vendor name")
    code_filter = c2.text_input(
        "Exception type", help="e.g. Price variance (matches the top finding)"
    )
    min_amt = c3.number_input("Minimum amount (₹)", min_value=0.0, value=0.0, step=1000.0)

tabs = st.tabs([f"{label} ({count_for(flt)})" for label, flt in TABS])
for tab, (label, flt) in zip(tabs, TABS, strict=True):
    with tab:
        try:
            res = client.list_invoices(status=flt, vendor=vendor or None, sort="severity")
        except client.ApiError as err:
            widgets.api_error(err)
            st.stop()
        items = res["items"]
        if code_filter:
            items = [
                i for i in items if code_filter.lower() in fmt.code_title(i["top_finding"]).lower()
            ]
        if min_amt:
            items = [i for i in items if i["total"] and float(i["total"]) >= min_amt]
        if not items:
            if label == "Needs review" and not (vendor or code_filter or min_amt):
                widgets.empty(
                    f"Nothing needs you right now 🎉 — {counts.get('AUTO_APPROVED', 0)} "
                    "invoices auto-approved."
                )
            else:
                widgets.empty("No invoices match.")
            continue
        df = pd.DataFrame(
            {
                "Status": [fmt.status_text(i["status"]) for i in items],
                "Vendor": [i["vendor"] or "—" for i in items],
                "Invoice #": [i["invoice_number"] or "—" for i in items],
                "PO #": [i["po_number"] or "—" for i in items],
                "Amount": [fmt.money(i["total"], i["currency"]) for i in items],
                "Top finding": [
                    fmt.code_title(i["top_finding"]) if i["top_finding"] else "—" for i in items
                ],
                "Age": [fmt.age(i["created_at"]) for i in items],
            }
        )
        event = st.dataframe(
            df,
            hide_index=True,
            width="stretch",
            on_select="rerun",
            selection_mode="single-row",
            key=f"queue-{label}",
            column_config={"PO #": st.column_config.Column("PO #", help=fmt.GLOSSARY["PO"])},
        )
        st.caption(
            f"Showing {len(items)} of {res['total']}. Sorted by severity, then amount, then age."
        )
        picked = event.selection.rows
        if picked and st.button("Open invoice", type="primary", key=f"open-{label}"):
            st.session_state["invoice_id"] = items[picked[0]]["id"]
            widgets.go("pages/3_Invoice.py")
        elif not picked:
            st.caption("Select a row to open it.")
