import pandas as pd
import streamlit as st
from matchmind_ui import client, fmt, widgets

widgets.setup("Home")
st.title("MatchMind")
st.caption("Invoices that need a person, and nothing else.")

try:
    m = client.metrics()
except client.ApiError as err:
    widgets.api_error(err)
    st.stop()

if m["invoices"] == 0:
    widgets.empty("No invoices yet. Upload a few to see them matched here.")
    widgets.link("pages/1_Upload.py", "Upload invoices →")
    st.stop()

by = m["by_status"]
open_exceptions = by.get("EXCEPTION", 0)
blocked = by.get("BLOCKED", 0)
stp = m["stp_rate"]

cols = st.columns([1, 1, 1, 1, 1.8])  # the last one holds a long ₹ amount
cols[0].metric("Invoices processed", m["decided"])
cols[1].metric(
    "STP rate",
    f"{stp:.0%}" if stp is not None else "—",
    help=fmt.GLOSSARY["STP"] + " Reviewer-approved exceptions do not count.",
)
cols[2].metric("Open exceptions", open_exceptions)
cols[3].metric("Blocked", blocked)
cols[4].metric(
    "Value at risk",
    fmt.money(m["value_at_risk_inr"], "INR"),
    help="Total of invoices still needing a decision (blocked + needs review), in INR.",
)
if m["value_at_risk_other_currency_invoices"]:
    st.caption(
        f"{m['value_at_risk_other_currency_invoices']} open invoice(s) in other currencies "
        "are not included in this total."
    )

needs = open_exceptions + blocked
if needs:
    widgets.link("pages/2_Queue.py", f"Review {needs} exception{'s' if needs != 1 else ''} →")
else:
    widgets.empty(
        f"Nothing needs you right now 🎉 — {by.get('AUTO_APPROVED', 0)} invoices auto-approved."
    )

st.subheader("Exceptions by type")
codes = m["exceptions_by_code"]
if codes:
    df = pd.DataFrame({"Invoices": list(codes.values())}, index=[fmt.code_title(c) for c in codes])
    st.bar_chart(df, horizontal=True)
    with st.expander("View as a table"):
        st.dataframe(df, width="stretch")
else:
    widgets.empty("No exceptions so far.")
