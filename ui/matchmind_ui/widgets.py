"""Shared Streamlit pieces: page setup, status badges, and the error / empty / processing states
from UI_UX.md §5. Model-derived text is always shown with st.text / dataframes, never as markdown
or HTML (SECURITY T3)."""

from typing import Any

import streamlit as st

from matchmind_ui import client, fmt

POLL_SECONDS = 2.0  # how often Upload and Invoice poll while a document is processing
AUTO_REFRESH = True  # tests switch this off so a "processing" page can be inspected
# Streamlit's tinted badges have light-coloured text (amber measures 3.2:1). Dark text on the same
# tint gives well over 4.5:1 (UI_UX §7); the icon and the word still carry the meaning.
DEMO_NOTICE = (
    "Public demo: synthetic sample invoices only, shared sandbox. If the live model is busy or the "
    "hourly limit is reached, recorded model output is replayed; the rules, status and audit trail "
    "are always computed live."
)
BADGE_CSS = "<style>.stMarkdownBadge { color: #1a1a1a !important; font-weight: 600; }</style>"


def _remember_reviewer() -> None:
    st.session_state["reviewer_name"] = st.session_state["reviewer_input"]


def setup(title: str) -> str:
    """Page config + sidebar. Returns the reviewer name sent as X-Reviewer."""
    st.set_page_config(page_title=f"{title} · MatchMind", layout="wide")
    # The name lives under its own key: a widget's own key is dropped when you switch pages, which
    # would silently turn "priya" into "reviewer" in the audit log.
    st.session_state.setdefault("reviewer_name", "reviewer")
    st.markdown(
        BADGE_CSS, unsafe_allow_html=True
    )  # a fixed string; no model text goes through here
    with st.sidebar:
        st.text_input(
            "Reviewer name",
            value=st.session_state["reviewer_name"],
            key="reviewer_input",
            on_change=_remember_reviewer,
            help="Recorded in the audit log next to every action you take.",
        )
        st.caption(f"API: {client.API_URL}")
        try:  # a short notice on every page of a public demo
            if client.config().get("demo_mode"):
                st.info(DEMO_NOTICE)
        except client.ApiError:
            pass  # each page reports an unreachable API itself
    return str(st.session_state["reviewer_name"]).strip() or "reviewer"


def link(page: str, label: str) -> None:
    """Page link that degrades to plain text when the page can't be resolved (e.g. under test)."""
    try:
        st.page_link(page, label=label)
    except Exception:  # noqa: BLE001 - navigation is a convenience, never a reason to crash
        st.caption(label)


def go(page: str) -> None:
    st.switch_page(page)


def status_badge(status: str) -> None:
    st.markdown(fmt.status_markdown(status))


def api_error(err: client.ApiError) -> None:
    """Error state: say what happened and offer a retry, never a stack trace."""
    if err.unreachable:
        st.error(
            f"Can't reach the MatchMind API at {client.API_URL}. "
            "Start it with `make api`, then retry."
        )
    else:
        st.error(err.message)
    st.button("Retry", key="retry-api")  # any click reruns the page


def empty(message: str) -> None:
    st.info(message)


def processing(message: str) -> None:
    st.info(f"⏳ {message}")


def help_for(term: str) -> str | None:
    return fmt.GLOSSARY.get(term)


def column_help(*terms: str) -> dict[str, Any]:
    return {t: st.column_config.Column(t, help=fmt.GLOSSARY[t]) for t in terms if t in fmt.GLOSSARY}
