import pandas as pd
import streamlit as st
from matchmind_ui import client, fmt, widgets

widgets.setup("Analytics")
st.title("Analytics")

try:
    m = client.metrics()
except client.ApiError as err:
    widgets.api_error(err)
    st.stop()

if m["decided"] == 0:
    widgets.empty("Nothing to chart yet. Process some invoices first.")
    st.stop()

c = st.columns(4)
c[0].metric("Invoices decided", m["decided"])
c[1].metric(
    "STP rate",
    f"{m['stp_rate']:.0%}" if m["stp_rate"] is not None else "—",
    help=fmt.GLOSSARY["STP"],
)
c[2].metric(
    "Avg processing time",
    f"{m['avg_processing_seconds']:.0f} s" if m["avg_processing_seconds"] is not None else "—",
)
c[3].metric(
    "Model calls",
    m["llm_calls"],
    help=f"{m['llm_input_tokens'] + m['llm_output_tokens']:,} tokens in total",
)

st.subheader("STP rate over time")
days = m["stp_by_day"]
if days:
    df = pd.DataFrame(days)
    df["STP rate (%)"] = (100 * df["stp"] / df["decided"]).round(1)
    chart = df.set_index("date")["STP rate (%)"]
    # one day has nothing to draw a line between, so show bars until there are two
    (st.line_chart if len(chart) > 1 else st.bar_chart)(chart)
    with st.expander("View as a table"):
        st.dataframe(
            df.rename(columns={"date": "Day", "decided": "Decided", "stp": "Straight-through"}),
            hide_index=True,
            width="stretch",
        )
else:
    widgets.empty("No decisions recorded yet.")

left, right = st.columns(2)
with left:
    st.subheader("Exceptions by type")
    codes = m["exceptions_by_code"]
    if codes:
        df = pd.DataFrame(
            {"Invoices": list(codes.values())}, index=[fmt.code_title(k) for k in codes]
        )
        st.bar_chart(df, horizontal=True)
        with st.expander("View as a table"):
            st.dataframe(df, width="stretch")
    else:
        widgets.empty("No exceptions so far.")
with right:
    st.subheader("Top vendors by exceptions")
    vendors = m["top_vendors"]
    if vendors:
        df = (
            pd.DataFrame(vendors)
            .set_index("vendor")[["flagged_invoices"]]
            .rename(columns={"flagged_invoices": "Flagged invoices"})
        )
        st.bar_chart(df, horizontal=True)
        with st.expander("View as a table"):
            st.dataframe(df, width="stretch")
    else:
        widgets.empty("No flagged vendors yet.")

st.subheader("Value at risk by vendor")
rows = [v for v in m["top_vendors"] if float(v["value_at_risk"]) > 0]
if rows:
    st.dataframe(
        pd.DataFrame(
            [
                {
                    "Vendor": v["vendor"],
                    "Flagged invoices": v["flagged_invoices"],
                    "Value at risk": fmt.money(v["value_at_risk"], "INR"),
                }
                for v in rows
            ]
        ),
        hide_index=True,
        width="stretch",
    )
    st.caption(
        f"Total still open: {fmt.money(m['value_at_risk_inr'], 'INR')} (INR invoices that are blocked or need review)."
    )
else:
    widgets.empty("Nothing is at risk right now.")
