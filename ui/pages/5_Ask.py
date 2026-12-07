"""Ask your invoices (UI_UX.md §4.6): one question box, three example chips, a table, an automatic
chart for category + number results, and the SQL behind it. Read-only, by design."""

from typing import Any

import pandas as pd
import streamlit as st
from matchmind_ui import client, widgets

widgets.setup("Ask")
st.title("Ask your invoices")
st.caption(
    "Questions about invoices, vendors and findings. Answers come from a read-only query: "
    "nothing here can change your data."
)

EXAMPLES = [
    "Vendors with most price variances",
    "Total value on hold",
    "Invoices blocked this week",
]


def _chip(question: str) -> None:
    st.session_state["ask_input"] = question
    st.session_state["ask_pending"] = question


def _submit() -> None:
    st.session_state["ask_pending"] = str(st.session_state.get("ask_input", "")).strip()


with st.form("ask-form", border=False):
    st.text_input(
        "Question",
        key="ask_input",
        placeholder="Ask about your invoices…",
        label_visibility="collapsed",
        max_chars=500,
    )
    st.form_submit_button("Ask", type="primary", on_click=_submit)

chips = st.columns(len(EXAMPLES))
for col, example in zip(chips, EXAMPLES, strict=True):
    col.button(example, key=f"chip-{example}", on_click=_chip, args=(example,), width="stretch")

pending = st.session_state.pop("ask_pending", None)
if pending:
    with st.spinner("Working out the answer…"):
        try:
            st.session_state["ask_result"] = {"question": pending, "data": client.ask(pending)}
        except client.ApiError as err:
            st.session_state["ask_result"] = {"question": pending, "error": err}

result: dict[str, Any] | None = st.session_state.get("ask_result")
if result is None:
    widgets.empty("Pick an example above, or type your own question.")
    st.stop()

st.markdown("**Question**")
st.text(result["question"])

if "error" in result:
    err: client.ApiError = result["error"]
    if err.unreachable or (err.status or 0) >= 500:
        widgets.api_error(err)
    else:
        st.warning(err.message)  # e.g. "I can only answer read-only questions about invoices…"
    st.stop()

data = result["data"]
if not data["rows"]:
    widgets.empty("No rows matched.")
else:
    df = pd.DataFrame(data["rows"], columns=data["columns"])
    hint = data["chart_hint"]
    if hint:
        chart = df.set_index(hint["x"])[hint["y"]]
        (st.line_chart if hint["type"] == "line" else st.bar_chart)(chart)
    st.dataframe(df, hide_index=True, width="stretch")  # always shown: the chart's text alternative
    shown = f"{data['row_count']} row{'s' if data['row_count'] != 1 else ''}"
    if data["truncated"]:
        shown += " (showing the first rows only; narrow the question to see the rest)"
    st.caption(shown)

if data.get("source") == "recorded":
    st.caption(
        "Answered from a recorded model answer (the live model is busy or the demo's hourly limit "
        "was reached). The query itself ran just now, read-only, on the current data."
    )

with st.expander("View SQL"):
    st.code(data["sql"], language="sql")
    st.caption("This is the exact read-only query that ran.")
